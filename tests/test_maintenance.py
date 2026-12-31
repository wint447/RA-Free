"""업데이트 전 자동 백업, 시험 변환, 복원과 포터블 데이터 이관을 임시 SQLite로 검증한다."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config

from ra_free import maintenance as m
from ra_free.database import initialize
from ra_free.paths import ROOT


# 데이터를 잃을 수 있는 경로만 모아 확인한다.
class MaintenanceTests(unittest.TestCase):
    # 테스트마다 별도 데이터 폴더를 준비한다.
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.data = self.base / "설치 데이터"
        self.data.mkdir()
        self.db = self.data / m.NAME

    # 지정한 구조 버전까지만 변환한 DB를 만든다.
    def make(self, path, revision):
        path.parent.mkdir(parents=True, exist_ok=True)
        config = Config(str(ROOT / "alembic.ini"))
        config.attributes["path"] = path
        command.upgrade(config, revision)

    # SQL 한 문장을 실행하고 첫 행을 돌려준다.
    def sql(self, path, text):
        with closing(sqlite3.connect(path)) as db:
            row = db.execute(text).fetchone()
            db.commit()
            return row

    # 백업 폴더에서 이름이 일치하는 항목을 찾는다.
    def saved(self, name):
        return sorted((self.data / "backups").glob(name))

    def test_migration_keeps_previous_database(self):
        self.make(self.db, "014")
        self.assertEqual(self.saved("*"), [])
        self.sql(self.db, "INSERT INTO settings(key, value) VALUES('표시', '이전')")
        initialize(self.db)
        self.assertEqual(m.check(self.db)["revision"], m.check(self.db)["head"])
        files = self.saved("before-014-to-*.db")
        self.assertEqual(len(files), 1)
        self.assertEqual(self.sql(files[0], "SELECT version_num FROM alembic_version"), ("014",))
        self.assertEqual(self.sql(files[0], "SELECT value FROM settings WHERE key='표시'"), ("이전",))
        initialize(self.db)
        self.assertEqual(len(self.saved("*")), 1)

    def test_new_database_has_no_backup(self):
        initialize(self.db)
        self.assertEqual(self.saved("*"), [])

    # 백업을 만들 수 없으면 구조를 바꾸지 않는다.
    def test_backup_failure_stops_migration(self):
        self.make(self.db, "014")
        (self.data / "backups").write_text("폴더를 만들 수 없음", "utf8")
        with self.assertRaises(OSError):
            initialize(self.db)
        self.assertEqual(self.sql(self.db, "SELECT version_num FROM alembic_version"), ("014",))

    def test_newer_database_is_refused(self):
        initialize(self.db)
        self.sql(self.db, "UPDATE alembic_version SET version_num='999'")
        for work in (m.check, m.trial):
            with self.assertRaises(m.NewerDatabase):
                work(self.db)
        self.assertEqual(self.saved("*"), [])

    def test_trial_leaves_original(self):
        self.make(self.db, "014")
        before = self.db.read_bytes()
        self.assertNotEqual(m.trial(self.db)["revision"], "014")
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual([p.name for p in self.data.iterdir()], [m.NAME])

    def test_restore_returns_database_and_settings(self):
        initialize(self.db)
        option = self.data / "aipet-options.txt"
        option.write_text("size=100", "utf8")
        folder = Path(m.snapshot(self.data)["folder"])
        self.sql(self.db, "INSERT INTO settings(key, value) VALUES('표시', '나중')")
        option.write_text("size=150", "utf8")
        kept = Path(m.restore(folder, self.data)["folder"])
        self.assertIsNone(self.sql(self.db, "SELECT value FROM settings WHERE key='표시'"))
        self.assertEqual(option.read_text("utf8"), "size=100")
        self.assertEqual(self.sql(kept / m.NAME, "SELECT value FROM settings WHERE key='표시'"), ("나중",))
        self.assertEqual((kept / option.name).read_text("utf8"), "size=150")

    # 손상된 DB도 버리지 않고 옮겨 둔 뒤 보관본으로 되돌린다.
    def test_restore_over_damaged_database(self):
        initialize(self.db)
        folder = Path(m.snapshot(self.data)["folder"])
        self.db.write_bytes(b"broken" * 500)
        kept = Path(m.restore(folder, self.data)["folder"])
        self.assertTrue((kept / m.NAME).read_bytes().startswith(b"broken"))
        self.assertTrue(m.check(self.db)["revision"])

    # 사용자가 만든 백업은 개수와 관계없이 남긴다.
    def test_snapshot_limit(self):
        initialize(self.db)
        (self.data / "backups").mkdir()
        (self.data / "backups" / "ra_free-user.db").write_text("x")
        names = [Path(m.snapshot(self.data)["folder"]).name for _ in range(5)]
        self.assertEqual([p.name for p in self.saved("update-*")], names[-m.KEEP:])
        self.assertEqual(len(self.saved("ra_free-user.db")), 1)

    # 시계가 같은 값을 돌려줘도 백업이 실패하거나 덮어쓰지 않는다.
    def test_same_clock(self):
        with patch.object(m, "stamp", side_effect=["1", "1", "1", "2"]):
            names = [m.dated_folder(self.data / "backups", "update-").name for _ in range(2)]
        self.assertEqual(names, ["update-1", "update-2"])

    def test_take_portable_data(self):
        source = self.base / "portable" / "data"
        source.mkdir(parents=True)
        initialize(source / m.NAME)
        self.sql(source / m.NAME, "INSERT INTO settings(key, value) VALUES('표시', '포터블')")
        for name in ("aipet-options.txt", "aipet-update.txt", "skins/AIPet.png", "backups/edits/원본.bak", "models/blobs/sha256-1", "logs/app.log"):
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_text(name, "utf8")
        before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
        self.assertEqual(set(m.take(source, self.data)), {"sessions", "messages", "memories", "projects", "models"})
        self.assertEqual({p: p.read_bytes() for p in source.rglob("*") if p.is_file()}, before)
        self.assertEqual(self.sql(self.db, "SELECT value FROM settings WHERE key='표시'"), ("포터블",))
        names = {p.relative_to(self.data).as_posix() for p in self.data.rglob("*") if p.is_file()}
        self.assertEqual(names, {m.NAME, "aipet-options.txt", "skins/AIPet.png", "backups/edits/원본.bak", "models/blobs/sha256-1"})
        self.sql(self.db, "UPDATE settings SET value='설치판' WHERE key='표시'")
        with self.assertRaises(ValueError):
            m.take(source, self.data)
        self.assertEqual(self.sql(self.db, "SELECT value FROM settings WHERE key='표시'"), ("설치판",))

    # 설치 프로그램은 종료 코드와 JSON만 보고 다음 단계를 정한다.
    def test_command_line(self):
        env = dict(os.environ, RA_DATA_DIR=str(self.data))
        run = lambda *args: subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "ra_free.maintenance", *args],
                                           cwd=ROOT, env=env, capture_output=True, timeout=60)
        self.assertEqual(run("upgrade").returncode, 0)
        self.assertIn("revision", json.loads(run("check").stdout))
        self.sql(self.db, "UPDATE alembic_version SET version_num='999'")
        job = run("check")
        self.assertEqual(job.returncode, 3)
        self.assertIn("새 버전", json.loads(job.stdout)["error"])


if __name__ == "__main__":
    unittest.main()
