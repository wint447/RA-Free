"""답변 단위 출처 보존, 검증 및 저장 실패 복구 테스트."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from sqlalchemy.exc import IntegrityError

import desktop_bridge as bridge
from ra_free.api import create_app
from ra_free.database import db_engine, repository
from ra_free.engine import chat
from ra_free.rag import index
from ra_free.rag.verification import file_state


class AnswerSourceTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, OLLAMA_MODEL="demo"))
        self.send = self.enterContext(patch("ra_free.engine.complete", return_value="ok"))
        self.db = base / "test.db"
        self.root = base / "app"
        self.root.mkdir()
        self.file = self.root / "auth.py"
        self.file.write_bytes(b"def login_user(): pass")
        self.key = index.register(self.db, str(self.root))
        index.refresh(self.db, self.key)
        self.scope = ("ollama", "demo", "room")

    def ask(self):
        chat("ollama", "room", "login_user", self.db, project_id=self.key)

    def load(self):
        return bridge.handle(dict(action="load", session="room", project_id=self.key), self.db)["rows"]

    def test_file_changes_and_clear(self):
        self.ask()
        self.assertEqual(self.load()[0]["sources"], [dict(path="auth.py", start=1, end=1,
                                                          method="keyword", status="unchanged")])
        self.file.write_bytes(b"def login_user(): pass # changed")
        self.assertEqual(self.load()[0]["sources"][0]["status"], "changed")
        self.ask()
        index.clear(self.db, self.key)
        self.assertEqual([r["sources"][0]["status"] for r in self.load()], ["changed", "unchanged"])
        self.file.unlink()
        self.assertEqual(self.load()[0]["sources"][0]["status"], "missing")
        self.root.rename(self.root.parent / "moved")
        self.assertEqual(self.load()[0]["sources"][0]["status"], "unavailable")

    def test_order_and_repeated_file_verification(self):
        (self.root / "second.py").write_bytes(b"def login_user(): pass")
        index.refresh(self.db, self.key)
        sent = []
        chat("ollama", "room", "login_user", self.db, project_id=self.key, sources=sent)
        self.ask()
        with patch("ra_free.database.repositories.messages.file_state", wraps=file_state) as verify:
            turns = self.load()
        self.assertEqual(len(sent), 2)
        self.assertEqual(verify.call_count, 2)
        self.assertEqual([item["path"] for item in turns[0]["sources"]], [s["path"] for s in sent])

    def test_hash_at_retrieval(self):
        def change(*args, **kwargs):
            self.file.write_bytes(b"def other(): pass")
            index.refresh(self.db, self.key)
            return "ok"
        self.send.side_effect = change
        self.ask()
        self.assertEqual(self.load()[0]["sources"][0]["status"], "changed")

    def test_history_api_and_scope(self):
        repository.save(self.db, self.scope, "old", "old answer", 1, project_id=self.key)
        repository.save(self.db, self.scope, "general", "ok", 1)
        self.ask()
        self.assertNotIn("sources", repository.history(self.db, *self.scope)[0])

        async def check():
            params = dict(provider="ollama", model="demo", session="room", project_id=self.key, limit=1)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.db)),
                                         base_url="http://127.0.0.1") as client:
                recent = (await client.get("/api/history", params=params)).json()[0]
                self.assertEqual(recent["sources"][0]["path"], "auth.py")
                self.assertNotIn("sha256", recent["sources"][0])
                old = (await client.get("/api/history", params=dict(params, offset=1))).json()[0]
                self.assertNotIn("sources", old)
        asyncio.run(check())

    def test_atomic_save(self):
        with db_engine(self.db).begin() as db:
            db.exec_driver_sql("""CREATE TRIGGER reject_source BEFORE INSERT ON answer_sources
                BEGIN SELECT RAISE(ABORT, 'test'); END""")
        with self.assertRaises(IntegrityError):
            self.ask()
        self.assertEqual(self.load(), [])

    def test_outside_path(self):
        self.assertEqual(file_state(self.root, "../test.db"), ("unavailable", None))
        self.assertEqual(file_state(self.root, str(self.db)), ("unavailable", None))
