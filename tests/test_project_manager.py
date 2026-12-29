"""관리 화면 전용 데이터와 읽기 전용 출처 조회를 검증한다."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import desktop_bridge as bridge
from ra_free.core.cancellation import Cancellation, Cancelled
from ra_free.engine import chat
from ra_free.rag import index, management


class ManagerTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, OLLAMA_MODEL="demo"))
        self.enterContext(patch("ra_free.engine.complete", return_value="ok"))
        self.db = base / "test.db"
        self.root = base / "project"
        self.root.mkdir()
        self.file = self.root / "example.py"
        self.file.write_bytes(b"\n\ndef login_user():\r\n    pass\r\n")
        (self.root / ".env").write_text("SECRET_VALUE", "utf8")
        (self.root / "other.bin").write_bytes(b"demo")
        self.key = index.register(self.db, str(self.root))
        index.refresh(self.db, self.key)
        self.req = dict(project_id=self.key, session="room", action="overview")

    def reference(self):
        chat("ollama", "room", "login_user", self.db, project_id=self.key)
        result = bridge.handle(self.req, self.db)
        return dict(self.req, action="preview", position=1, question=result["rows"][0]["id"])

    def test_report(self):
        result = bridge.handle(self.req, self.db)
        self.assertEqual(result["entries"], [dict(path="example.py", chunks=1, vectors=0)])
        self.assertEqual(len(result["excluded"]), 2)
        self.assertNotIn("SECRET_VALUE", str(result))
        self.assertNotIn("def login_user", str(result))

    def test_preview(self):
        req = self.reference()
        result = bridge.handle(req, self.db)
        self.assertEqual(result["content"], "    3  def login_user():\n    4      pass")
        (self.root / ".raignore").write_text("example.py", "utf8")
        with self.assertRaises(ValueError):
            bridge.handle(req, self.db)
        (self.root / ".raignore").write_text("", "utf8")
        self.file.write_text("changed", "utf8")
        with self.assertRaises(ValueError):
            bridge.handle(req, self.db)
        self.file.unlink()
        with self.assertRaises(ValueError):
            bridge.handle(req, self.db)

    def test_scope(self):
        req = self.reference()
        other = self.root.parent / "other"
        other.mkdir()
        k = index.register(self.db, str(other))
        for change in [dict(session="other"), dict(project_id=k), dict(position=2), dict(question=999)]:
            with self.assertRaises(ValueError):
                bridge.handle(dict(req, **change), self.db)

    def test_cancel_reindex(self):
        self.file.write_text("changed", "utf8")
        token = Cancellation()
        def stop(item):
            if item["type"] == "INDEX_PROGRESS":
                token.cancel()
        with self.assertRaises(Cancelled):
            bridge.reindex(self.req, stop, token, self.db)
        self.assertEqual(index.refresh(self.db, self.key)["updated"], 1)

    def test_reindex(self):
        self.file.write_text("changed", "utf8")
        (self.root / "invalid.txt").write_bytes(b"hello\x00")
        events = []
        bridge.reindex(self.req, events.append, Cancellation(), self.db)
        self.assertEqual(events[-1]["type"], "COMPLETED")
        self.assertEqual(events[-2]["done"], events[-2]["total"])
        report = events[-1]["report"]
        self.assertEqual(report["updated"], 1)
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(len(report["excluded"]), 2)
