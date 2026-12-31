"""배포 폴더에 개인 파일이 들어가지 않고 이전 사용자 데이터가 유지되는지 검증한다."""
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("package_build", ROOT / "packaging" / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


# 내려받기 없이 파일 선별과 교체 규칙만 확인한다.
class PackageTests(unittest.TestCase):
    # 테스트마다 빈 폴더를 준비한다.
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))

    def test_publish(self):
        source = self.base / "private"
        source.mkdir()
        package = source / "test.exe"
        package.write_bytes(b"new")
        target = self.base / package.name
        target.write_bytes(b"old")
        with self.assertRaises(SystemExit):
            build.publish(package, self.base, "invalid")
        self.assertEqual(target.read_bytes(), b"old")
        build.publish(package, self.base, build.sha256(b"new").hexdigest())
        self.assertEqual(target.read_bytes(), b"new")
        self.assertTrue(package.exists())
        self.assertFalse(list(self.base.glob(".publish-*")))

    def test_release_info(self):
        import json
        build.release_info(self.base, "0.3.3", 701, "b"*64)
        path = self.base / "release.json"
        info = json.loads(path.read_text("utf8"))
        self.assertEqual((info["product"], info["version"], info["size"], info["sha256"]),
                         ("AIPet", "0.3.3", 701, "b"*64))
        self.assertTrue(info["notes"].strip())
        build.release_info(self.base, "0.3.4", 705, "c"*64)
        self.assertEqual(json.loads(path.read_text("utf8"))["version"], "0.3.4")
        self.assertEqual(list(self.base.iterdir()), [path])

    def test_release_audit(self):
        source = self.base / "release"
        source.mkdir()
        package = self.base / "a.zip"
        config = source / "app.ini"
        config.write_text("mode=installed")
        build.archive(source, package, "AIPet")
        build.audit(package, source)
        config.write_text("mode=portable")
        with self.assertRaises(SystemExit):
            build.audit(package, source)
        for name, data in ((".env.local", "x"), ("skins/custom.png", "x"), ("data/log.txt", "x"),
                           ("local.db", "x"), ("secret.ini", "API_KEY=example123456")):
            file = source / name
            file.parent.mkdir(exist_ok=True)
            file.write_text(data)
            build.archive(source, package, "AIPet")
            with self.assertRaises(SystemExit, msg=name):
                build.audit(package, source)
            file.unlink()

    # 실제 소스에서 엔진 파일만 복사된다.
    def test_app_files(self):
        build.copy_app(self.base)
        names = {f.relative_to(self.base).as_posix() for f in self.base.rglob("*") if f.is_file()}
        self.assertTrue({"desktop_bridge.py", "alembic.ini", "ra_free/paths.py", "ra_free/database/v1.sql",
                         "migrations/env.py"} <= names)
        self.assertFalse([n for n in names if ".env" in n or n.endswith((".db", ".log", ".pyc", ".png"))])

    # 엔진 폴더에 섞인 설정 파일이나 DB는 조용히 담지 않고 중단한다.
    def test_unexpected_file(self):
        root = self.base / "root"
        (root / "ra_free").mkdir(parents=True)
        for name in (".env", "memo.db"):
            (root / "ra_free" / name).write_text("x")
            with self.assertRaises(SystemExit):
                build.copy_app(self.base / "out", root)
            (root / "ra_free" / name).unlink()

    # 다시 만들어도 포터블판에서 쓰던 data는 그대로 남고 예전 프로그램 파일은 없어진다.
    def test_replace_keeps_data(self):
        target, fresh = self.base / "AIPet", self.base / "fresh"
        (target / "data").mkdir(parents=True)
        (target / "data" / "ra_free.db").write_text("대화", "utf8")
        (target / "old.txt").write_text("old")
        fresh.mkdir()
        (fresh / "AIPet.exe").write_text("new")
        build.replace(fresh, target)
        self.assertEqual((target / "data" / "ra_free.db").read_text("utf8"), "대화")
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["AIPet.exe", "data"])
        self.assertEqual([p.name for p in self.base.iterdir()], ["AIPet"])

    # 받아 둔 엔진 파일이 바뀌었으면 담지 않고 지운다.
    def test_engine_hash(self):
        store = self.base / "ollama-0.40.26"
        rows = (ROOT / "packaging" / "ollama.files").read_text("ascii").splitlines()
        for name in (row[66:] for row in rows):
            (store / name).parent.mkdir(parents=True, exist_ok=True)
            (store / name).write_text("changed")
        with self.assertRaises(SystemExit):
            build.copy_engine(self.base / "out", self.base)
        self.assertFalse((store / rows[0][66:]).exists())
        self.assertFalse((self.base / "out").exists())
        self.assertFalse([row for row in rows if "cuda" in row])

    # 소스를 고친 뒤 EXE를 다시 빌드하지 않았으면 중단한다.
    def test_stale_exe(self):
        (self.base / "desktop").mkdir()
        exe, source = self.base / "AIPet.exe", self.base / "desktop" / "PetPaths.cs"
        exe.write_text("x")
        source.write_text("x")
        os.utime(source, (1, 1))
        self.assertEqual(build.check_exe(self.base), exe)
        os.utime(exe, (0, 0))
        with self.assertRaises(SystemExit):
            build.check_exe(self.base)

    # 배포 패키지가 pyproject의 필수 의존성을 빠뜨리지 않는다.
    def test_requirements(self):
        rows = [line.lower() for line in (ROOT / "packaging" / "requirements.txt").read_text("utf8").splitlines() if "==" in line]
        self.assertTrue(all("--hash=sha256:" in row for row in rows))
        self.assertLessEqual({"sqlalchemy", "alembic", "httpx", "pypdf"}, {row.partition("==")[0] for row in rows})


if __name__ == "__main__":
    unittest.main()
