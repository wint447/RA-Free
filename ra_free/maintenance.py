"""설치 프로그램이 부르는 DB 검사, 보관, 복원과 포터블 데이터 이관. 결과는 한 줄 JSON이다."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time

from alembic.config import Config
from alembic.script import ScriptDirectory

from . import paths
from .database import DB, backup, initialize

NAME = "ra_free.db"
KEEP = 3


# 이 프로그램보다 새 버전이 만든 DB임을 다른 오류와 구분한다.
class NewerDatabase(ValueError):
    pass


# 폴더 이름에 쓸 겹치지 않는 시각을 만든다.
def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


# 시각 이름의 보관 폴더를 만든다. Windows 시계가 아직 바뀌지 않아 이름이 겹치면 잠시 뒤 다시 만든다.
def dated_folder(parent, prefix):
    parent.mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        folder = parent / (prefix + stamp())
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            time.sleep(0.01)
    raise FileExistsError("백업 폴더를 만들지 못했습니다.")


# 비정상 종료로 남은 저널을 먼저 정리해야 읽기 전용 복사가 된다.
def copy_db(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
    return backup(source, target)


# 화면 설정과 사용자가 만든 .env만 고른다.
def setting_files(folder):
    return [file for file in (*sorted(folder.glob("aipet-*.txt")), folder / ".env") if file.is_file()]


# DB가 손상되지 않았고 이 프로그램이 읽을 수 있는 구조인지 확인한다.
def check(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("DB가 손상되어 읽을 수 없습니다.")
        row = db.execute("SELECT version_num FROM alembic_version").fetchone()
    script = ScriptDirectory.from_config(Config(str(paths.ROOT / "alembic.ini")))
    if row is None or row[0] not in {item.revision for item in script.walk_revisions()}:
        raise NewerDatabase("DB가 이 프로그램보다 새 버전에서 만들어졌습니다.")
    return dict(revision=row[0], head=script.get_current_head())


# 실제 DB는 그대로 두고 사본을 새 구조로 바꿔 본다.
def trial(path):
    with TemporaryDirectory(dir=path.parent, prefix="trial-", ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / NAME
        copy_db(path, copy)
        check(copy)
        initialize(copy)
        return check(copy)


# 업데이트 전의 DB와 설정을 한 폴더에 보관하고 오래된 업데이트 보관본만 정리한다.
def snapshot(data):
    folder = dated_folder(data / "backups", "update-")
    copy_db(data / NAME, folder / NAME)
    for file in setting_files(data):
        shutil.copy2(file, folder / file.name)
    for old in sorted(folder.parent.glob("update-*"))[:-KEEP]:
        shutil.rmtree(old, ignore_errors=True)
    return dict(folder=str(folder))


# 보관본을 확인하고 현재 상태도 따로 보관한 뒤 DB와 설정을 같은 시점으로 되돌린다.
def restore(folder, data):
    check(folder / NAME)
    kept = dated_folder(data / "backups", "before-restore-")
    if (data / NAME).is_file():
        try:
            copy_db(data / NAME, kept / NAME)
        except sqlite3.Error:
            # 손상된 DB도 나중에 살펴볼 수 있게 파일 그대로 남긴다.
            (kept / NAME).unlink(missing_ok=True)
            for file in data.glob(NAME + "*"):
                shutil.copy2(file, kept / file.name)
    for file in setting_files(data):
        shutil.copy2(file, kept / file.name)
    fresh = data / (NAME + ".restore")
    fresh.unlink(missing_ok=True)
    copy_db(folder / NAME, fresh)
    # 이전 DB의 저널이 남아 있으면 복원한 DB에 잘못 적용된다.
    for suffix in ("-journal", "-wal", "-shm"):
        (data / (NAME + suffix)).unlink(missing_ok=True)
    os.replace(fresh, data / NAME)
    for file in setting_files(folder):
        shutil.copy2(file, data / file.name)
    return dict(folder=str(kept))


# 모든 표의 행을 읽어 두 DB의 내용이 같은지 비교할 값을 만든다.
def fingerprint(path):
    result = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
            if (sql or "").upper().startswith("CREATE VIRTUAL"):
                continue
            digest, count = sha256(), 0
            for row in db.execute('SELECT * FROM "' + name.replace('"', '""') + '"'):
                digest.update(repr(row).encode("utf8", "surrogatepass"))
                count += 1
            result[name] = count, digest.hexdigest()
    return result


# 내장 엔진으로 받은 모델도 복사해 다시 내려받지 않게 한다. 공간이 부족하면 대화만 옮긴다.
def take_models(source, target):
    files = [file for file in source.rglob("*") if file.is_file() and not file.is_symlink()]
    size = sum(file.stat().st_size for file in files)
    if not size or target.exists() or shutil.disk_usage(target.parent).free < size + 500_000_000:
        return False
    fresh = target.with_name("models.import")
    shutil.rmtree(fresh, ignore_errors=True)
    try:
        for file in files:
            place = fresh / file.relative_to(source)
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, place)
        fresh.rename(target)
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
    return True


# 포터블판의 대화, 설정, 스킨과 되돌리기 백업을 복사한다. 원본과 이미 있는 DB는 바꾸지 않는다.
def take(source, data):
    if not (source / NAME).is_file():
        raise ValueError("선택한 폴더에 AIPet 대화 기록이 없습니다.")
    if (data / NAME).exists():
        raise ValueError("이 PC에 저장된 대화가 이미 있어 가져오지 않았습니다.")
    check(source / NAME)
    data.mkdir(parents=True, exist_ok=True)
    fresh = data / (NAME + ".import")
    fresh.unlink(missing_ok=True)
    try:
        copy_db(source / NAME, fresh)
        rows = fingerprint(fresh)
        if rows != fingerprint(source / NAME):
            raise ValueError("가져온 내용이 원본과 다릅니다. 포터블판을 종료하고 다시 시도하세요.")
        for file in setting_files(source):
            # 포터블판과 설치판이 같은 외장 모델 폴더를 동시에 관리하지 않게 한다.
            if file.name in {"aipet-model-location.txt", "aipet-update.txt"}:
                continue
            if not (data / file.name).exists():
                shutil.copy2(file, data / file.name)
        for name in ("skins", "backups/edits"):
            if (source / name).is_dir():
                for file in (source / name).iterdir():
                    place = data / name / file.name
                    if file.is_file() and not file.is_symlink() and not place.exists():
                        place.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(file, place)
        models = take_models(source / "models", data / "models")
        # DB를 마지막에 놓아 중간에 멈추면 다시 가져올 수 있게 한다.
        os.replace(fresh, data / NAME)
    finally:
        fresh.unlink(missing_ok=True)
    return {name: rows[name][0] for name in ("sessions", "messages", "memories", "projects")} | {"models": models}


# 작업 이름과 경로를 받아 실행한다. 종료 코드 3은 DB가 더 새 버전이라는 뜻이다.
def main(args):
    sys.stdout.reconfigure(encoding="utf8")
    try:
        if not paths.PACKAGED:
            raise ValueError("배포판에서만 사용할 수 있습니다.")
        op, *rest = args
        if op == "upgrade":
            initialize()
            result = check(DB)
        else:
            work = dict(check=lambda: check(DB), trial=lambda: trial(DB), snapshot=lambda: snapshot(paths.DATA),
                        restore=lambda: restore(Path(rest[0]), paths.DATA), take=lambda: take(Path(rest[0]), paths.DATA))
            result = work[op]()
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except NewerDatabase as exc:
        print(json.dumps(dict(error=str(exc)), ensure_ascii=False))
        return 3
    except ValueError as exc:
        print(json.dumps(dict(error=str(exc)), ensure_ascii=False))
        return 1
    except Exception as exc:
        # 원문 예외에는 경로가 들어 있을 수 있어 종류만 알린다.
        print(json.dumps(dict(error=f"데이터 작업에 실패했습니다. ({type(exc).__name__})"), ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
