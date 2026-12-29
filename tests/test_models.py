"""설치 모델 조회, 선택 저장, 대화 적용과 외부 실행 모델 차단을 검증한다."""
import asyncio
from http.client import HTTPConnection
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from fake_ollama import FakeOllama
from ra_free import model_registry as registry
from ra_free.api import create_app
from ra_free.database import db_engine, repository
from ra_free.diagnostics import ProviderError
from ra_free.engine import chat, stream_chat
from ra_free.providers import settings


# Ollama 응답과 같은 형식의 설치 모델 한 건을 만든다.
def model(name, *abilities, **extra):
    return dict(name=name, size=10**9, capabilities=list(abilities),
                details=dict(family="test", parameter_size="1B", context_length=8192)) | extra


# 임시 DB와 모의 Ollama에서 모델 선택을 검증한다.
class ModelTests(unittest.TestCase):
    # 대화용, 임베딩, 외부 실행 모델이 설치된 상태를 준비한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo"}, clear=True))
        self.db = base / "test.db"
        self.ollama = FakeOllama()
        self.addCleanup(self.ollama.stop)
        self.ollama.models = [model("vector:1b", "embedding"), model("demo:latest", "completion"),
                              model("small:1b", "completion", "tools"),
                              model("big:cloud", "completion", remote_host="https://example.invalid")]
        self.enterContext(patch("ra_free.model_registry.HTTPConnection", self.connect))

    # 고정된 Ollama 주소 대신 모의 서버에 연결한다.
    def connect(self, host, port, timeout):
        return HTTPConnection(host, self.ollama.server_port, timeout=timeout)

    # 사용할 수 있는 모델을 먼저 표시하고 제외 사유와 .env 선택을 알린다.
    def test_overview(self):
        data = registry.overview(self.db)
        self.assertEqual((data["selected"], data["source"], data["available"]), ("demo", "env", True))
        rows = {row["name"]: row for row in data["models"]}
        self.assertEqual([r["selectable"] for r in data["models"]], [True, True, False, False])
        self.assertTrue(rows["demo:latest"]["selected"])
        self.assertIn("대화용", rows["vector:1b"]["reason"])
        self.assertIn("외부", rows["big:cloud"]["reason"])
        self.assertNotIn("example.invalid", str(data))

    # 기능 목록이 없는 이전 Ollama에서도 임베딩 모델을 구분한다.
    def test_old_ollama(self):
        rows = [registry.describe(dict(name=name)) for name in ("nomic-embed-text", "llama")]
        self.assertEqual([row["selectable"] for row in rows], [False, True])

    # 저장한 선택은 .env보다 우선하고 해제하면 되돌아간다.
    def test_select_and_reset(self):
        self.assertEqual(registry.select(self.db, " small:1b "), "small:1b")
        self.assertEqual(settings("ollama", self.db)[0], "small:1b")
        self.assertEqual(settings("ollama")[0], "demo")
        self.assertEqual(registry.select(self.db, "demo"), "demo:latest")
        self.assertEqual(registry.reset(self.db), "demo")
        self.assertEqual(settings("ollama", self.db)[0], "demo")

    # 설치되지 않거나 대화에 쓸 수 없는 모델은 기존 선택을 바꾸지 않는다.
    def test_reject(self):
        registry.select(self.db, "small:1b")
        for name, error in [("none:1b", LookupError), ("vector:1b", ValueError), ("big:cloud", ValueError)]:
            with self.assertRaises(error):
                registry.select(self.db, name)
        self.ollama.models = []
        self.assertFalse(registry.overview(self.db)["available"])
        self.ollama.models = [dict(broken=1)]
        with self.assertRaises(ProviderError):
            registry.overview(self.db)
        self.assertEqual(settings("ollama", self.db)[0], "small:1b")

    # 일반 응답과 스트리밍이 선택한 모델로 요청한다.
    def test_chat_uses_selection(self):
        registry.select(self.db, "small:1b")
        with patch("ra_free.engine.complete", return_value="답변") as send:
            chat("ollama", "방", "질문", self.db)
        self.assertEqual(send.call_args.kwargs["model"], "small:1b")
        used = []

        # 스트리밍에 전달된 모델만 기록하고 완료 신호를 보낸다.
        def fake(name, context, cancel, messages=None, tools=None):
            used.append(name)
            yield "DELTA", dict(content="답")
            yield "USAGE", dict(input_tokens=1, output_tokens=1, finish_reason="stop")

        with patch("ra_free.engine.stream", fake):
            self.assertEqual(list(stream_chat("ollama", "방", "질문", self.db))[-1]["type"], "COMPLETED")
        self.assertEqual(used, ["small:1b"])
        self.assertEqual(len(repository.history(self.db, "ollama", "small:1b", "방")), 2)

    # 모델을 바꿔도 같은 대화방을 이어 쓰고 답변마다 사용한 모델을 남긴다.
    def test_shared_room(self):
        with patch("ra_free.engine.complete", return_value="답변") as send:
            chat("ollama", "방", "첫 질문", self.db)
            registry.select(self.db, "small:1b")
            chat("ollama", "방", "둘째 질문", self.db)
        self.assertIn("첫 질문", str(send.call_args.args[1]))
        rows = repository.history(self.db, "ollama", "small:1b", "방")
        self.assertEqual([row["model"] for row in rows], ["demo", "small:1b"])
        self.assertEqual(repository.sessions(self.db, 10, 0),
                         [dict(provider="ollama", model="small:1b", session="방", turns=2)])

    # 이전 버전에서 모델별로 나뉜 같은 이름의 대화방은 내용을 섞지 않고 이름만 구분한다.
    def test_migration(self):
        from alembic import command
        from alembic.config import Config
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        config.attributes["path"] = self.db
        command.upgrade(config, "009")
        with db_engine(self.db).begin() as db:
            db.exec_driver_sql("INSERT INTO providers VALUES(1,'ollama',1),(2,'openai',0)")
            db.exec_driver_sql("INSERT INTO models(id,provider_id,name) VALUES(1,1,'a'),(2,1,'b'),(3,2,'c')")
            for room, title in [(1, "방"), (2, "방"), (3, "방")]:
                db.exec_driver_sql("INSERT INTO sessions(id,model_id,title) VALUES(?,?,?)", (room, room, title))
                key = room * 2
                db.exec_driver_sql("INSERT INTO messages(id,session_id,role,content) VALUES(?,?,'user','q')",
                                   (key, room))
                db.exec_driver_sql("INSERT INTO messages(id,session_id,role,content,reply_to) "
                                   "VALUES(?,?,'assistant',?,?)", (key + 1, room, f"답{room}", key))
        for provider, title, reply in [("ollama", "방", ("답2", "b")), ("ollama", "방 (a)", ("답1", "a")),
                                       ("openai", "방", ("답3", "c"))]:
            rows = repository.history(self.db, provider, "c", title)
            self.assertEqual([(row["answer"], row["model"]) for row in rows], [reply])

    # 번호와 일부 이름을 해석하고 모호하거나 제외된 모델은 거절한다.
    def test_pick(self):
        rows = registry.installed()
        for text, name in [("2", "small:1b"), ("SMALL", "small:1b"), ("demo", "demo:latest")]:
            self.assertEqual(registry.pick(rows, text), name)
        for text, error in [("m", ValueError), ("9", LookupError), ("cloud", LookupError)]:
            with self.assertRaises(error):
                registry.pick(rows, text)

    # 채팅 창의 조회, 변경, 초기화 요청과 모델 미설정 상태를 확인한다.
    def test_bridge(self):
        import desktop_bridge as bridge
        self.enterContext(patch("desktop_bridge.ensure_ollama"))
        self.assertFalse(bridge.handle(dict(action="models"), self.db)["saved"])
        data = bridge.handle(dict(action="models", model="small"), self.db)
        self.assertEqual((data["model"], data["saved"], data["available"]), ("small:1b", True, True))
        for name in ("none", " ", 3):
            with self.assertRaises(ValueError):
                bridge.handle(dict(action="models", model=name), self.db)
        self.assertEqual(bridge.handle(dict(action="models", reset=True), self.db)["model"], "demo")
        os.environ["OLLAMA_MODEL"] = ""
        self.assertEqual(bridge.handle(dict(action="load", session="방"), self.db)["model"], "")

    # 실제 전송 본문에도 지정한 모델 이름이 들어가는지 확인한다.
    def test_request_body(self):
        from ra_free.providers import complete
        with patch("ra_free.providers.HTTPConnection") as conn:
            conn.return_value.getresponse.return_value.status = 500
            with self.assertRaises(ProviderError):
                complete("ollama", [], model="small:1b")
        self.assertIn(b'"small:1b"', conn.return_value.request.call_args.args[2])

    # API의 조회, 저장, 해제와 오류 코드를 확인한다.
    def test_api(self):
        asyncio.run(self.check_api())

    # 비동기 클라이언트로 경로별 응답을 순서대로 검사한다.
    async def check_api(self):
        transport = httpx.ASGITransport(app=create_app(self.db))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            url = "/api/models/local"
            self.assertEqual((await client.get(url)).json()["source"], "env")
            reply = await client.put(url, json=dict(model="small:1b"))
            self.assertEqual(reply.json(), dict(selected="small:1b"))
            self.assertEqual((await client.get("/api/models")).json()["models"][0]["model"], "small:1b")
            limits = (await client.get("/api/engine/limits")).json()
            self.assertIn("small:1b", [row["name"] for row in limits])
            for name, code in [("none", 404), ("vector:1b", 422), (" ", 422)]:
                self.assertEqual((await client.put(url, json=dict(model=name))).status_code, code)
            self.assertEqual((await client.delete(url)).json(), dict(selected="demo"))
            with patch("ra_free.model_registry.HTTPConnection") as conn:
                conn.return_value.request.side_effect = ConnectionRefusedError
                self.assertEqual((await client.get(url)).status_code, 502)


if __name__ == "__main__":
    unittest.main()
