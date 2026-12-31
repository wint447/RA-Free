"""대화 DB의 이상을 구분하고, 백업 목록에서 고른 시점으로 되돌린다. 화면 설정 파일은 바꾸지 않는다."""
from contextlib import closing
from datetime import datetime, timezone
import os
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory

from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError

from . import maintenance, paths
from .database import DB, backend, initialize

# 화면에 보여줄 백업 수. 오래된 파일은 지우지 않고 목록에서만 뺀다.
SHOWN = 30
KINDS = (("update-*/" + maintenance.NAME, "업데이트 전"), ("before-restore-*/" + maintenance.NAME, "복원 전"),
         ("manual-*.db", "직접 만든 백업"), ("before-*-to-*.db", "구조 변경 전"), ("ra_free-*.db", "명령으로 만든 백업"))
SIDE = ("-journal", "-wal", "-shm")
GUIDE = {
    "DB_DAMAGED": "대화 파일이 손상되었습니다. 설정의 대화 백업에서 이전 시점을 골라 복원하세요.",
    "DB_NEWER": "더 새 버전의 AIPet이 만든 대화 파일입니다. 최신 버전을 설치하세요.",
    "DB_LOCKED": "다른 작업이 대화 파일을 사용하고 있습니다. 잠시 뒤 다시 시도하세요.",
    "DB_ACCESS": "대화 파일을 읽거나 쓸 수 없습니다. 데이터 폴더의 권한을 확인하세요.",
    "DB_FULL": "디스크 공간이 부족해 대화를 저장하지 못했습니다. 공간을 비운 뒤 다시 시도하세요.",
}
ERRORS = {"SQLITE_CORRUPT": "DB_DAMAGED", "SQLITE_NOTADB": "DB_DAMAGED", "SQLITE_BUSY": "DB_LOCKED", "SQLITE_LOCKED": "DB_LOCKED",
          "SQLITE_CANTOPEN": "DB_ACCESS", "SQLITE_READONLY": "DB_ACCESS", "SQLITE_PERM": "DB_ACCESS", "SQLITE_FULL": "DB_FULL"}


# SQLite 파일을 쓰는 저장소인지 확인한다. PostgreSQL은 자체 도구로 백업한다.
def supported(db):
    return db != DB or backend() == "sqlite"


# 원문 예외를 화면에 보여줄 원인 코드로 바꾸고, DB 문제가 아니면 None을 돌려준다.
def cause(exc):
    if isinstance(exc, CommandError):
        return "DB_NEWER"
    exc = getattr(exc, "orig", None) or exc
    name = getattr(exc, "sqlite_errorname", None) or ""
    # SQLITE_IOERR_READ처럼 뒤에 붙은 세부 이름은 앞부분으로 구분한다.
    return next((code for key, code in ERRORS.items() if name.startswith(key)), None)


# 이 프로그램이 읽을 수 있는 DB 구조 번호를 모은다.
def revisions():
    script = ScriptDirectory.from_config(Config(str(paths.ROOT / "alembic.ini")))
    return {item.revision for item in script.walk_revisions()}


# 대화를 불러오기 전에 파일 손상과 새 버전 여부를 확인한다. 아직 만들지 않은 DB는 정상이다.
def problem(db):
    if not db.is_file():
        return None
    try:
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=rw", uri=True, timeout=3)) as conn:
            if conn.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                return "DB_DAMAGED"
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='alembic_version'").fetchone():
                return None
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            return "DB_NEWER" if row and row[0] not in revisions() else None
    except sqlite3.Error as exc:
        return cause(exc) or "DB_ACCESS"


# 백업 하나의 시각, 종류와 들어 있는 대화 수를 읽는다. 대화 내용은 읽지 않는다.
def describe(file, folder, kind, known):
    found = re.search(r"(\d{8}T\d{6})\d*Z", file.relative_to(folder).as_posix())
    when = (datetime.strptime(found[1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc) if found
            else datetime.fromtimestamp(file.stat().st_mtime, timezone.utc))
    item = dict(id=file.relative_to(folder).as_posix(), kind=kind, time=when.astimezone().strftime("%Y-%m-%d %H:%M"),
                order=when.timestamp(), state="ok", chats=0, turns=0, memories=0)
    try:
        with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            if not row or row[0] not in known:
                item["state"] = "newer"
            for key, table in (("chats", "sessions"), ("turns", "messages"), ("memories", "memories")):
                if table in tables:
                    item[key] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    except sqlite3.Error:
        item["state"] = "broken"
    return item


# 데이터 폴더의 백업을 최신순으로 정리한다. 링크로 연결된 파일은 제외한다.
def backups(db):
    folder, known = db.parent / "backups", revisions()
    rows = {}
    for pattern, kind in KINDS:
        for file in folder.glob(pattern):
            if file.is_file() and not file.is_symlink() and file.resolve().is_relative_to(folder.resolve()):
                rows.setdefault(file, kind)
    items = sorted((describe(file, folder, kind, known) for file, kind in rows.items()), key=lambda row: row["order"], reverse=True)
    return items[:SHOWN]


# 지금 대화를 새 백업 파일로 저장한다.
def save(db):
    if not db.is_file():
        raise ValueError("아직 저장된 대화가 없습니다.")
    room(db, db.stat().st_size)
    target = db.parent / "backups" / f"manual-{maintenance.stamp()}.db"
    try:
        maintenance.copy_db(db, target)
    except sqlite3.Error as exc:
        # 손상된 원본에서 만든 불완전한 파일은 목록에 남기지 않는다.
        target.unlink(missing_ok=True)
        raise ValueError(GUIDE[cause(exc) or "DB_DAMAGED"]) from exc


# 복사하는 동안 디스크가 가득 차지 않게 먼저 확인한다.
def room(db, size):
    if shutil.disk_usage(db.parent).free < size + 50_000_000:
        raise ValueError(GUIDE["DB_FULL"])


# 지금 대화를 보관한다. 손상돼 읽을 수 없으면 파일을 그대로 복사한다.
def keep(db):
    if not db.is_file():
        return None
    folder = maintenance.dated_folder(db.parent / "backups", "before-restore-")
    try:
        maintenance.copy_db(db, folder / maintenance.NAME)
    except sqlite3.Error:
        (folder / maintenance.NAME).unlink(missing_ok=True)
        for suffix in ("", *SIDE):
            file = db.with_name(db.name + suffix)
            if file.is_file():
                shutil.copy2(file, folder / (maintenance.NAME + suffix))
    return folder


# 크기와 수정 시각으로 다른 작업이 DB를 바꿨는지 확인한다.
def mark(db):
    info = db.stat() if db.is_file() else None
    return info and (info.st_size, info.st_mtime_ns)


# 준비한 DB로 한 번에 교체한다. 남은 저널은 먼저 치우고 실패하면 제자리로 돌린다.
def swap(fresh, db):
    moved = []
    try:
        for suffix in SIDE:
            file, place = db.with_name(db.name + suffix), fresh.with_name("old" + suffix)
            if file.is_file():
                os.replace(file, place)
                moved.append((place, file))
        os.replace(fresh, db)
    except OSError:
        for place, file in moved:
            os.replace(place, file)
        raise


# 고른 백업을 별도 폴더에서 검사하고 현재 구조로 변환한 뒤에만 지금 대화와 바꾼다.
def restore(db, name):
    item = next((row for row in backups(db) if row["id"] == name), None)
    if item is None:
        raise ValueError("백업을 찾지 못했습니다. 다시 검사한 뒤 골라 주세요.")
    if item["state"] == "newer":
        raise ValueError(GUIDE["DB_NEWER"])
    source = db.parent / "backups" / name
    room(db, source.stat().st_size * 3 + (db.stat().st_size if db.is_file() else 0))
    with TemporaryDirectory(dir=db.parent, prefix="restore-", ignore_cleanup_errors=True) as folder:
        fresh = paths.Path(folder) / "fresh.db"
        try:
            maintenance.copy_db(source, fresh)
            maintenance.check(fresh)
            initialize(fresh)
            maintenance.check(fresh)
        except (sqlite3.Error, ValueError, CommandError) as exc:
            raise ValueError("이 백업은 손상되어 복원할 수 없습니다. 다른 백업을 고르세요. 지금 대화는 그대로입니다.") from exc
        before = mark(db)
        kept = keep(db)
        try:
            # 보관하는 사이 저장된 대화가 있으면 잃지 않게 중단한다.
            if mark(db) != before:
                raise PermissionError
            swap(fresh, db)
        except OSError as exc:
            if kept:
                shutil.rmtree(kept, ignore_errors=True)
            raise ValueError("다른 작업이 대화 파일을 사용하고 있어 복원하지 않았습니다. 잠시 뒤 다시 시도하세요.") from exc


# 화면 요청에 따라 백업하거나 복원하고 최신 목록을 돌려준다.
def handle(req, db):
    if not supported(db):
        raise ValueError("SQLite 저장소에서만 사용할 수 있습니다.")
    if req.get("op") == "save":
        save(db)
    elif req.get("op") == "restore" and isinstance(req.get("id"), str):
        restore(db, req["id"])
    elif req.get("op") is not None:
        raise ValueError("백업 요청을 확인하세요.")
    return dict(backups=backups(db))
