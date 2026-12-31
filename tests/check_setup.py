"""실제 설치 파일로 설치, 업데이트, 실패 복구와 제거를 확인한다. packaging/build.py --mode installed를 먼저 실행한다.

모든 위치를 임시 폴더와 시험용 레지스트리 키로 바꾸므로 사용 중인 AIPet, 바로가기와 앱 목록을 건드리지 않는다."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib.util
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
import winreg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ra_free.maintenance import fingerprint
spec = importlib.util.spec_from_file_location("package_build", ROOT / "packaging" / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
# 다음 버전에서 DB 구조가 바뀌는 상황을 흉내 낸다. {check}에 실패 조건을 넣는다.
NEXT = '''from alembic import op
revision = "{number}"
down_revision = "015"
def upgrade():
{check}
    op.execute("CREATE TABLE later (id INTEGER)")
def downgrade():
    op.execute("DROP TABLE later")
'''
BROKEN = '    raise RuntimeError("broken")'
# 시험 변환은 통과하지만 실제 DB에서만 실패해 교체 뒤의 복구를 확인한다.
LATE = '''    path = op.get_bind().exec_driver_sql("PRAGMA database_list").first()[2]
    if "trial-" not in path:
        raise RuntimeError("late")'''


# 배포 폴더에 다음 버전의 변경을 더해 설치 파일을 만든다.
def make(base, version, check=None, damage=False):
    work = base / f"{version}-{'damaged' if damage else 'ok'}"
    work.mkdir()
    source = work / "AIPet"
    shutil.copytree(Path(os.getenv("AIPET_DIST") or ROOT / "dist") / "AIPet-installed", source)
    if check is not None:
        (source / "app" / "migrations" / "versions" / "016_later.py").write_text(NEXT.format(number="016", check=check), "utf8")
    package = work / "payload.zip"
    build.archive(source, package, "AIPet", 1)
    setup = work / "setup.exe"
    build.compile_setup(setup, version, work, package)
    if damage:
        data = bytearray(setup.read_bytes())
        data[len(data) // 2] ^= 255
        setup.write_bytes(data)
    return setup


# 시험마다 분리된 설치 위치와 레지스트리 키를 맡는다.
class Home:
    # 겹치지 않는 폴더를 만든다.
    def __init__(self, base, name):
        self.root = base / f"{name} 사용자-{uuid.uuid4().hex[:8]}"
        self.root.mkdir()
        self.program, self.data = self.root / "Programs" / "AIPet", self.root / "AIPet"
        self.old = self.program.with_name("AIPet.previous")
        self.db = self.data / "ra_free.db"
        self.key = "Software\\AIPet-Test\\" + self.root.name

    # 설치 파일이나 제거 파일을 무인으로 실행하고 결과 안내를 읽는다.
    def run(self, exe, *args, ok=True):
        log = self.root / f"log-{uuid.uuid4().hex}.txt"
        subprocess.run([str(exe), "/silent", f"/root={self.root}", f"/log={log}", *args], timeout=90)
        # 제거 파일은 임시 사본에서 이어서 작업한다.
        for _ in range(300):
            if log.is_file() and log.stat().st_size:
                break
            time.sleep(0.1)
        time.sleep(0.1)
        code, _, text = log.read_text("utf8").partition("\n")
        assert (code == "0") is ok, f"{args}: {code} {text}"
        return text

    # 레지스트리 값을 읽고 없으면 None을 돌려준다.
    def value(self, key, name):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key + "\\" + key) as handle:
                return winreg.QueryValueEx(handle, name)[0]
        except FileNotFoundError:
            return None

    # 설치된 버전을 읽는다.
    def version(self):
        return (self.program / "AIPet.version").read_text("utf8")

    # DB의 한 값을 읽거나 바꾼다.
    def sql(self, text, path=None):
        with closing(sqlite3.connect(path or self.db)) as db:
            row = db.execute(text).fetchone()
            db.commit()
            return row and row[0]

    # 내장 Python으로 지정한 데이터 폴더의 DB를 만든다.
    def seed(self, setup_folder, data, text):
        env = dict(os.environ, RA_DATA_DIR=str(data))
        subprocess.run([str(setup_folder / "runtime" / "python.exe"), "-B", "-m", "ra_free.maintenance", "upgrade"],
                       cwd=setup_folder / "app", env=env, check=True, capture_output=True, timeout=60)
        self.sql(f"INSERT INTO settings(key, value) VALUES('표시', '{text}')", data / "ra_free.db")

    # DB에 남긴 표시를 읽는다.
    def mark(self):
        return self.sql("SELECT value FROM settings WHERE key='표시'")

    # 시험용 레지스트리 키를 지운다.
    def clean(self):
        for name in ("Uninstall\\AIPet", "Uninstall", "Run", ""):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, (self.key + "\\" + name).rstrip("\\"))
            except OSError:
                pass


# 포터블 이관, 설치, 업데이트와 되돌리기를 차례로 확인한다.
def normal(base, files):
    home = Home(base, "정상")
    try:
        portable = home.root / "포터블"
        shutil.copytree(Path(os.getenv("AIPET_DIST") or ROOT / "dist") / "AIPet-installed", portable)
        (portable / "AIPet.mode").write_text("portable")
        home.seed(portable, portable / "data", "포터블")
        (portable / "data" / "aipet-options.txt").write_text("size=125", "utf8")
        text = home.run(files["one"], f"/import={portable}", "/autostart")
        assert "가져온 내용" in text and home.mark() == "포터블" and home.version() == "0.1.0", text
        assert (home.data / "aipet-options.txt").read_text("utf8") == "size=125"
        assert (portable / "data" / "ra_free.db").is_file()
        links = [home.root / "start" / "AIPet.lnk", home.root / "desktop" / "AIPet.lnk"]
        assert all(link.is_file() for link in links)
        assert home.value("Run", "AIPet") == f'"{home.program / "AIPet.exe"}"'
        assert home.value("Uninstall\\AIPet", "DisplayVersion") == "0.1.0"
        assert home.value("Uninstall\\AIPet", "EstimatedSize") > 30000
        assert "이미 있어" in home.run(files["one"], f"/import={portable}", ok=False)

        # 바탕 화면 바로가기를 지운 선택은 업데이트 뒤에도 유지한다.
        links[1].unlink()
        (home.program / "내 메모.txt").write_text("사용자 파일", "utf8")
        assert "0.2.0" in home.run(files["two"])
        assert home.version() == "0.2.0" and home.mark() == "포터블" and home.sql("SELECT version_num FROM alembic_version") == "016"
        assert links[0].is_file() and not links[1].exists() and home.value("Run", "AIPet")
        assert (home.old / "내 메모.txt").is_file()
        assert "더 새로운" in home.run(files["one"], ok=False) and home.version() == "0.2.0"

        # 이전 버전은 새 DB를 읽지 못하므로 업데이트 전 대화로 함께 돌아간다.
        home.sql("UPDATE settings SET value='업데이트 뒤' WHERE key='표시'")
        assert "0.1.0" in home.run(home.program / "AIPet-Uninstall.exe", "/rollback")
        assert home.version() == "0.1.0" and home.mark() == "포터블" and home.sql("SELECT version_num FROM alembic_version") == "015"
        assert (home.old / "AIPet.version").read_text("utf8") == "0.2.0"
        kept = list((home.data / "backups").glob("before-restore-*/ra_free.db"))
        assert len(kept) == 1 and home.sql("SELECT value FROM settings WHERE key='표시'", kept[0]) == "업데이트 뒤"
        assert home.value("Uninstall\\AIPet", "DisplayVersion") == "0.1.0"

    finally:
        home.clean()


# 데이터를 남기는 제거, 재설치와 모두 지우는 제거를 차례로 확인한다.
def remove(base, files):
    home = Home(base, "제거")
    try:
        links = [home.root / "start" / "AIPet.lnk", home.root / "desktop" / "AIPet.lnk"]
        home.run(files["one"], "/autostart")
        home.seed(home.program, home.data, "보존")
        (home.program / "내 메모.txt").write_text("사용자 파일", "utf8")
        home.run(home.program / "AIPet-Uninstall.exe", "/uninstall")
        assert not home.program.exists() and home.mark() == "보존" and not any(link.exists() for link in links)
        assert home.value("Run", "AIPet") is None and home.value("Uninstall\\AIPet", "DisplayName") is None
        assert [p.name for p in home.program.parent.rglob("*.txt")] == ["내 메모.txt"]

        home.run(files["one"], "/nodesktop")
        assert home.mark() == "보존" and links[0].is_file() and not links[1].exists()
        (home.data / "내 파일.txt").write_text("남김", "utf8")
        home.run(home.program / "AIPet-Uninstall.exe", "/uninstall", "/purge")
        assert [p.name for p in home.data.iterdir()] == ["내 파일.txt"]
        assert not home.program.exists()
    finally:
        home.clean()


# 업데이트가 어느 단계에서 실패해도 이전 프로그램과 대화가 그대로인지 확인한다.
def failure(base, files):
    home = Home(base, "실패")
    try:
        home.run(files["one"])
        home.seed(home.program, home.data, "원본")
        before = home.db.read_bytes()

        # 프로그램과 대화가 처음 상태인지 확인한다.
        def same():
            assert home.version() == "0.1.0" and home.db.read_bytes() == before
            assert not home.program.with_name("AIPet.new").exists()

        assert "손상" in home.run(files["damaged"], ok=False)
        same()
        home.run(files["broken"], ok=False)
        same()
        rows = fingerprint(home.db)
        home.run(files["late"], ok=False)
        # 교체 뒤의 실패는 백업에서 복원하므로 파일 바이트 대신 모든 표의 내용을 비교한다.
        assert fingerprint(home.db) == rows and home.mark() == "원본"
        before = home.db.read_bytes()
        same()
        assert home.value("Uninstall\\AIPet", "DisplayVersion") == "0.1.0"
        with open(home.program / "app" / "main.py", "rb"):
            assert "열려 있는" in home.run(files["two"], ok=False)
        same()

    finally:
        home.clean()


# 교체 도중 멈춘 설치를 이어서 끝내고 위험한 설치 위치를 거절한다.
def recover(base, files):
    home = Home(base, "복구")
    try:
        home.run(files["one"])
        home.seed(home.program, home.data, "원본")
        # 교체 도중 전원이 꺼져 프로그램 폴더가 없는 상태에서 다시 실행한다.
        home.program.rename(home.old)
        home.run(files["two"])
        assert home.version() == "0.2.0" and home.mark() == "원본"

        other = home.root / "사진"
        other.mkdir()
        (other / "a.txt").write_text("x")
        for folder in (other, home.data, home.data / "안쪽", Path("C:/"), "상대 경로"):
            home.run(files["two"], f"/dir={folder}", ok=False)
        assert "다른 위치" in home.run(files["two"], f"/dir={home.root / '새 위치' / 'AIPet'}", ok=False)
        assert (other / "a.txt").read_text() == "x"
    finally:
        home.clean()


# 실행 중인 AIPet은 정상 종료한 뒤 교체하고 작업 중이면 건드리지 않는다.
def running(base, files):
    home = Home(base, "실행")
    job = None
    try:
        home.run(files["one"])
        env = dict(os.environ, AIPET_DATA_DIR=str(home.data))
        job = subprocess.Popen([str(home.program / "AIPet.exe")], env=env)
        time.sleep(4)
        assert job.poll() is None
        home.run(files["two"])
        assert job.wait(10) == 0 and home.version() == "0.2.0"

        job = subprocess.Popen([str(home.program / "runtime" / "python.exe"), "-c", "import time; time.sleep(80)"])
        assert "진행 중" in home.run(files["two"], ok=False)
        assert job.poll() is None and home.version() == "0.2.0"
        assert "진행 중" in home.run(home.program / "AIPet-Uninstall.exe", "/uninstall", ok=False)
        assert home.version() == "0.2.0" and home.value("Uninstall\\AIPet", "DisplayName") == "AIPet"
    finally:
        if job and job.poll() is None:
            job.kill()
            job.wait()
        home.clean()


# 설치 파일을 준비하고 서로 독립된 다섯 흐름을 동시에 확인한다.
def main():
    failed = 0
    with tempfile.TemporaryDirectory(prefix="aipet-setup-", ignore_cleanup_errors=True) as folder:
        base = Path(folder)
        kinds = dict(one=("0.1.0",), two=("0.2.0", "    pass"), broken=("0.3.0", BROKEN), late=("0.4.0", LATE),
                     damaged=("0.2.0", None, True))
        with ThreadPoolExecutor(5) as pool:
            files = dict(zip(kinds, pool.map(lambda args: make(base, *args), kinds.values())))
            jobs = {test.__name__: pool.submit(test, base, files) for test in (normal, remove, failure, recover, running)}
            for name, job in jobs.items():
                try:
                    job.result()
                    print("OK", name)
                except Exception:
                    failed += 1
                    print("FAIL", name)
                    traceback.print_exc(file=sys.stdout)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, "Software\\AIPet-Test")
    except OSError:
        pass
    return failed


if __name__ == "__main__":
    sys.exit(main())
