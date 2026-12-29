"""실제 Ollama 호출 없이 벡터 검색과 키워드 대체 동작을 확인한다."""
import asyncio
import os
import desktop_bridge as bridge
from ra_free.core.cancellation import Cancellation
from ra_free.engine import chat
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from ra_free.api import create_app
from ra_free.database import db_engine
from ra_free.rag import embeddings, hybrid, index


class HybridTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.db = base / "test.db"
        self.root = base / "app"
        self.root.mkdir()
        (self.root / "main.py").write_text("def login_user(): pass", "utf8")
        self.key = index.register(self.db, str(self.root))
        index.refresh(self.db, self.key)
        self.vector = [1.0] + [0.0] * 1023
        with patch.object(embeddings, "model_digest", return_value="a"), \
                patch.object(embeddings, "embed", return_value=[self.vector]):
            embeddings.build(self.db, self.key, None)
        self.digest = self.enterContext(patch.object(hybrid, "model_digest", return_value="a"))
        self.embed = self.enterContext(patch.object(hybrid, "embed", return_value=[self.vector]))

    def test_fusion(self):
        rows = hybrid.search(self.db, self.key, "login_user")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sources"], ["keyword", "vector"])
        self.assertAlmostEqual(rows[0]["score"], 2/61)
        rows = hybrid.search(self.db, self.key, "사용자 인증")
        self.assertEqual(rows[0]["sources"], ["vector"])

    def test_file_limit_and_order(self):
        rows = [dict(path="a", start_line=i, end_line=i) for i in range(4)]
        last = dict(path="b", start_line=1, end_line=1)
        hits = hybrid.fuse(rows, [last, rows[2]])
        self.assertEqual(hits[0]["start_line"], 2)
        self.assertEqual([r["path"] for r in hits], ["a", "a", "b"])

    def test_fallback(self):
        expected = hybrid.search(self.db, self.key, "login_user", mode="keyword")
        self.digest.assert_not_called()
        self.digest.return_value = "outdated"
        self.assertEqual(hybrid.search(self.db, self.key, "login_user"), expected)
        self.embed.assert_not_called()
        self.digest.return_value = "a"
        self.embed.side_effect = [httpx.ReadTimeout("timeout"), [[0]], [[float("nan")]*1024]]
        for _ in range(3):
            self.assertEqual(hybrid.search(self.db, self.key, "login_user"), expected)

    def test_stale_and_low_similarity(self):
        self.embed.return_value = [[0, 1] + [0]*1022]
        self.assertFalse(hybrid.search(self.db, self.key, "사용자 인증"))
        self.embed.return_value = [self.vector]
        with db_engine(self.db).begin() as db:
            db.exec_driver_sql("UPDATE chunk_embeddings SET input_hash='invalid'")
        self.assertFalse(hybrid.search(self.db, self.key, "사용자 인증"))

    def test_project_and_partial_cache(self):
        other = self.root.parent / "other"
        other.mkdir()
        (other / "main.py").write_text("other_project", "utf8")
        key = index.register(self.db, str(other))
        index.refresh(self.db, key)
        self.assertFalse(hybrid.search(self.db, key, "login_user"))
        self.digest.assert_not_called()
        (self.root / "extra.py").write_text("new_symbol", "utf8")
        index.refresh(self.db, self.key)
        rows = hybrid.search(self.db, self.key, "new_symbol")
        self.assertEqual({r["path"] for r in rows}, {"main.py", "extra.py"})

    @patch.dict(os.environ, OLLAMA_MODEL="demo")
    def test_chat_and_desktop_stream(self):
        req = dict(session="room", project_id=self.key, prompt="사용자 인증")
        with patch.object(bridge, "ensure_ollama"), patch("ra_free.engine.complete", return_value="ok") as send:
            result = bridge.handle(dict(req, action="send"), self.db)
            self.assertIn("def login_user", send.call_args.args[1][-1]["content"])
            self.assertEqual(result["sources"][0]["method"], "vector")
            events = []
            chunks = iter([("DELTA", {"content": "ok"}),
                           ("USAGE", dict(input_tokens=20, output_tokens=1, finish_reason="stop"))])
            with patch("ra_free.engine.stream", return_value=(item for item in chunks)) as stream:
                bridge.stream_answer(req, events.append, Cancellation(), self.db)
            self.assertEqual(events[-1]["type"], "COMPLETED")
            self.assertIn("def login_user", stream.call_args.args[1].messages[-1]["content"])
            ready = next(e for e in events if e["type"] == "CONTEXT_READY")
            self.assertEqual(ready["sources"], result["sources"])
            rows = bridge.handle(dict(req, action="load"), self.db)["rows"]
            self.assertEqual([r["sources"][0]["method"] for r in rows], ["vector", "vector"])
            self.assertTrue(all(r["sources"][0]["status"] == "unchanged" for r in rows))

    @patch.dict(os.environ, OLLAMA_MODEL="demo", OPENAI_MODEL="remote", OPENAI_API_KEY="dummy")
    @patch("ra_free.engine.complete", return_value="ok")
    def test_scope_and_followup(self, send):
        for provider, project in (("ollama", None), ("openai", self.key)):
            chat(provider, "room", "사용자 인증", self.db, project_id=project)
            self.assertNotIn("login_user", str(send.call_args.args[1]))
        self.embed.assert_not_called()
        chat("ollama", "room", "사용자 인증", self.db, project_id=self.key)
        sources = []
        chat("ollama", "room", "왜?", self.db, project_id=self.key, sources=sources)
        self.assertEqual(sources[0]["method"], "vector")
        self.assertIn("사용자 인증", self.embed.call_args.args[2][0])

    def test_vector_button(self):
        events = []
        with patch.object(bridge, "ensure_ollama"), patch.object(embeddings, "model_digest", return_value="b"), \
                patch.object(embeddings, "embed", return_value=[self.vector]):
            bridge.update_vectors(dict(project_id=self.key), events.append, Cancellation(), self.db)
        self.assertEqual([e["type"] for e in events], ["START", "INDEX_PROGRESS", "COMPLETED"])
        self.assertEqual(events[-1]["done"], 1)

    def test_api(self):
        async def check():
            url = f"/api/projects/{self.key}/search"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.db)),
                                         base_url="http://127.0.0.1") as client:
                params = {"q": "사용자 인증"}
                hit = (await client.get(url, params=params)).json()[0]
                self.assertEqual(hit["sources"], ["vector"])
                self.assertEqual((hit["path"], hit["start"]), ("main.py", 1))
                self.assertEqual((await client.get(url, params=dict(params, mode="keyword"))).json(), [])
                self.assertEqual((await client.get(url, params=dict(params, mode="bad"))).status_code, 422)
        asyncio.run(check())
