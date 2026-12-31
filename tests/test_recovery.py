"""대화 DB의 이상 구분, 백업 목록과 복원이 지금 대화를 잃지 않는지 임시 SQLite로 검증한다."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config

import desktop_bridge as bridge
from fake_ollama import FakeOllama
from ra_free import health, maintenance as m, recovery as r
from ra_free.database import initialize
from ra_free.diagnostics import ProviderError
from ra_free.ollama_config import preload
from ra_free.paths import ROOT


# 데이터를 잃을 수 있는 경로를 모아 확인한다.
class RecoveryTests(unittest.TestCase):
    # 표시를 하나 넣은 DB와 별도 데이터 폴더를 준비한다.
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True))) / "설치 데이터"
        self.data.mkdir()
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", self.data / "logs"))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo"}))
        self.db = self.data / m.NAME
        initialize(self.db)
        self.mark("처음")

    # DB에 구분할 값을 쓴다.
    def mark(self, value, path=None):
        with closing(sqlite3.connect(path or self.db)) as conn:
            conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('표시', ?)", (value,))
            conn.commit()

    # DB에 쓴 값을 읽는다.
    def value(self, path=None):
        with closing(sqlite3.connect(path or self.db)) as conn:
            return conn.execute("SELECT value FROM settings WHERE key='표시'").fetchone()[0]

    # 화면이 보내는 요청을 실행한다.
    def ask(self, **req):
        return bridge.handle(dict(action="backups", **req), self.db)["backups"]

    # 작업용 임시 폴더가 남지 않았는지 확인한다.
    def clean(self):
        self.assertEqual([p.name for p in self.data.glob("restore-*")], [])

    # 저장한 시점으로 돌아가고, 복원 전 대화로 다시 돌아올 수 있다.
    def test_save_and_restore(self):
        settings = self.data / "aipet-options.txt"
        settings.write_text("size=125")
        first = self.ask(op="save")
        self.assertEqual([(b["kind"], b["state"]) for b in first], [("직접 만든 백업", "ok")])
        self.mark("나중")
        rows = self.ask(op="restore", id=first[0]["id"])
        self.assertEqual((self.value(), settings.read_text()), ("처음", "size=125"))
        kept = next(b for b in rows if b["kind"] == "복원 전")
        self.ask(op="restore", id=kept["id"])
        self.assertEqual(self.value(), "나중")
        json.dumps(rows)
        self.clean()

    # 이전 구조의 백업은 사본에서 변환하고 원본 백업은 바꾸지 않는다.
    def test_old_schema(self):
        old = self.data / "backups" / "before-014-to-015-20261231T010203000000Z.db"
        old.parent.mkdir()
        config = Config(str(ROOT / "alembic.ini"))
        config.attributes["path"] = old
        command.upgrade(config, "014")
        self.mark("옛날", old)
        before = old.read_bytes()
        self.ask(op="restore", id=old.name)
        self.assertEqual(self.value(), "옛날")
        checked = m.check(self.db)
        self.assertEqual(checked["revision"], checked["head"])
        self.assertEqual(old.read_bytes(), before)

    # 손상된 현재 파일은 그대로 보관하고 정상 백업으로 바꾼다.
    def test_damaged_database(self):
        item = self.ask(op="save")[0]
        self.db.write_bytes(b"broken" * 1000)
        self.assertEqual(r.problem(self.db), "DB_DAMAGED")
        with self.assertRaisesRegex(ValueError, "손상"):
            self.ask(op="save")
        self.assertEqual(len(self.ask()), 1)
        rows = self.ask(op="restore", id=item["id"])
        self.assertIsNone(r.problem(self.db))
        self.assertEqual(self.value(), "처음")
        kept = next(b for b in rows if b["kind"] == "복원 전")
        self.assertEqual(kept["state"], "broken")
        self.assertEqual((self.data / "backups" / kept["id"]).read_bytes(), b"broken" * 1000)

    # 손상된 백업, 새 버전 백업과 목록 밖의 경로는 지금 대화를 바꾸지 않는다.
    def test_bad_backups(self):
        self.ask(op="save")
        folder = self.data / "backups"
        good = next(folder.glob("manual-*.db"))
        for name in ("manual-1.db", "manual-2.db"):
            (folder / name).write_bytes(good.read_bytes())
        data = bytearray(good.read_bytes())
        data[4096 * 3:4096 * 12] = b"\xff" * 4096 * 9
        (folder / "manual-1.db").write_bytes(data)
        with closing(sqlite3.connect(folder / "manual-2.db")) as conn:
            conn.execute("UPDATE alembic_version SET version_num='999'")
            conn.commit()
        self.mark("현재")
        before = self.db.read_bytes()
        states = {b["id"]: b["state"] for b in self.ask()}
        self.assertEqual(states["manual-2.db"], "newer")
        for name in ("manual-1.db", "manual-2.db", "../ra_free.db", str(self.db), "없음"):
            with self.assertRaises(ValueError):
                self.ask(op="restore", id=name)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(list(folder.glob("before-restore-*")), [])
        self.clean()

    # 다른 작업이 파일을 열고 있으면 바꾸지 않고 저널도 제자리에 둔다.
    def test_busy_database(self):
        item = self.ask(op="save")[0]
        self.mark("현재")
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("SELECT * FROM settings").fetchall()
            with self.assertRaisesRegex(ValueError, "사용하고"):
                self.ask(op="restore", id=item["id"])
        self.assertEqual(self.value(), "현재")
        self.assertEqual(list((self.data / "backups").glob("before-restore-*")), [])
        side = self.db.with_name(self.db.name + "-journal")
        side.write_text("journal")
        fresh = self.data / "fresh.db"
        fresh.write_text("x")
        real = os.replace
        with patch("ra_free.recovery.os.replace", side_effect=lambda a, b: real(a, b) if b != self.db else (_ for _ in ()).throw(PermissionError())):
            with self.assertRaises(PermissionError):
                r.swap(fresh, self.db)
        self.assertEqual(side.read_text(), "journal")

    # 보관하는 사이에 저장된 새 대화를 덮어쓰지 않는다.
    def test_changed_while_keeping(self):
        item = self.ask(op="save")[0]
        real = r.keep

        def late(db):
            folder = real(db)
            self.mark("방금 저장")
            os.utime(db, (1, 1))
            return folder
        with patch.object(r, "keep", late), self.assertRaisesRegex(ValueError, "사용하고"):
            self.ask(op="restore", id=item["id"])
        self.assertEqual(self.value(), "방금 저장")

    # 공간이 부족하면 시작하지 않는다.
    def test_no_space(self):
        with patch("ra_free.recovery.shutil.disk_usage", return_value=shutil_usage(1000)), self.assertRaisesRegex(ValueError, "공간"):
            self.ask(op="save")
        self.assertFalse((self.data / "backups").exists())

    # 진단은 DB 문제를 원인별 코드로 구분하고 나머지 검사와 백업 목록을 함께 돌려준다.
    def test_health_codes(self):
        self.ask(op="save")
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE alembic_version SET version_num='999'")
            conn.commit()
        cases = [("DB_NEWER", None), ("DB_DAMAGED", b"broken" * 1000)]
        with patch("ra_free.model_registry.installed", return_value=[]), patch("ra_free.environment.machine", return_value=[]):
            for code, data in cases:
                if data:
                    self.db.write_bytes(data)
                result = health.inspect(self.db)
                store = next(c for c in result["checks"] if c["name"] == "대화 저장소")
                self.assertEqual((store["state"], store["code"]), ("fail", code))
                self.assertEqual(len(result["backups"]), 1)
        self.assertEqual(r.cause(sqlite3.OperationalError("x")), None)

    # 잠긴 DB는 손상으로 안내하지 않는다.
    def test_locked(self):
        real = sqlite3.connect
        with closing(real(self.db)) as conn:
            conn.execute("BEGIN EXCLUSIVE")
            with patch("ra_free.recovery.sqlite3.connect", lambda *a, **k: real(*a, **dict(k, timeout=0))):
                self.assertEqual(r.problem(self.db), "DB_LOCKED")


# 엔진과 모델 오류를 원인별로 구분하는지 확인한다.
class EngineCauseTests(unittest.TestCase):
    # 고정한 상태에서 AI 서버 검사의 코드를 읽는다.
    def code(self, state, **patches):
        with TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "app").mkdir()
            if patches.get("exe"):
                (base / "ollama").mkdir()
                (base / "ollama" / "ollama.exe").write_text("x")
            if patches.get("location"):
                (base / "aipet-model-location.txt").write_text(str(base / "없음"), "utf8")
            with patch("ra_free.health.event"), patch("ra_free.paths.ROOT", base / "app"), patch("ra_free.paths.DATA", base), \
                    patch("ra_free.health.occupied", return_value=patches.get("port", False)):
                return health.engine_problem(ProviderError("MODEL_CONNECTION", "x"), dict(state=state))["code"]

    def test_engine_codes(self):
        self.assertEqual(self.code("engine"), "ENGINE_MISSING")
        self.assertEqual(self.code("engine", exe=True), "ENGINE_STOPPED")
        self.assertEqual(self.code("engine", exe=True, location=True), "MODEL_FOLDER")
        self.assertEqual(self.code("stopped", port=True), "PORT_CONFLICT")
        self.assertEqual(self.code("stopped"), "OLLAMA_STOPPED")
        self.assertEqual(self.code("missing"), "OLLAMA_MISSING")

    # 모델을 불러오지 못한 이유를 서버 원문 없이 코드로 바꾼다.
    def test_load_errors(self):
        for status, text, code in ((404, "not found", "MODEL_NOT_FOUND"), (500, "requires more system memory private", "MODEL_MEMORY"),
                                   (500, "unable to load model private", "MODEL_LOAD"), (503, "busy", "PRELOAD_FAILED")):
            with TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.dict(os.environ, {"OLLAMA_MODEL": "demo", "RA_KEEP_ALIVE": "10m"}), \
                    patch("ra_free.diagnostics.LOG_DIR", Path(folder)), patch("ra_free.model_limits.sync", return_value=None):
                server = FakeOllama()
                try:
                    os.environ["RA_OLLAMA_PORT"] = str(server.server_port)
                    server.fail = status, text
                    with self.assertRaises(ProviderError) as caught:
                        preload(Path(folder) / "test.db")
                finally:
                    server.stop()
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("private", str(caught.exception))


# 남은 공간만 정한 디스크 정보를 만든다.
def shutil_usage(free):
    from types import SimpleNamespace
    return SimpleNamespace(free=free)


if __name__ == "__main__":
    unittest.main()
