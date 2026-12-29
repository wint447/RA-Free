"""외부 전송 승인, 비용 계산, 사용량 해석, 취소와 로컬 자료 차단을 검증한다."""
from datetime import date
import json
from http.client import HTTPConnection
import os
import socket
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch
import io
from types import SimpleNamespace

import httpx
from sqlalchemy.orm import Session

import desktop_bridge as bridge
import main
from ra_free import external, pricing
from ra_free.api import create_app
from ra_free.core.cancellation import Cancellation, Cancelled
from ra_free.database import db_engine, repository
from ra_free.database.models import GenerationRun, SystemPrompt
from ra_free.diagnostics import ProviderError
from ra_free.engine import chat
from ra_free.providers import complete

MODEL = "gemini-3.8-flash"


# 실시간 출력을 쓰지 않는 공통 외부 전송 절차를 정해진 응답으로 확인한다. 스트리밍은 test_external_stream.py가 맡는다.
class ExternalTests(unittest.TestCase):
    # 가짜 키와 임시 DB, 정상 응답을 준비한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.logs = base / "logs"
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", self.logs))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo", "GEMINI_MODEL": MODEL,
                                                  "GEMINI_API_KEY": "secret-key"}, clear=True))
        self.db = base / "test.db"
        self.enterContext(patch("desktop_bridge.STREAMING", ("ollama",)))
        self.conn = self.enterContext(patch("ra_free.providers.HTTPSConnection")).return_value
        self.respond(dict(candidates=[dict(content=dict(parts=[dict(text="외부 답")]), finishReason="STOP")],
                          usageMetadata=dict(promptTokenCount=100, candidatesTokenCount=20, thoughtsTokenCount=80)))

    # 다음 요청이 받을 상태 코드와 본문을 정한다.
    def respond(self, data, status=200):
        reply = self.conn.getresponse.return_value
        reply.status, reply.read.return_value = status, json.dumps(data).encode()

    # 확인 창과 같은 순서로 미리보기를 만든다.
    def preview(self, prompt="질문", session="방"):
        return bridge.handle(dict(action="estimate", provider="gemini", session=session, prompt=prompt), self.db)["estimate"]

    # 브리지로 전송하고 이벤트 목록을 받는다.
    def send(self, approval, prompt="질문", session="방", token=None):
        events = []
        bridge.ask_external(dict(provider="gemini", session=session, prompt=prompt, approval=approval),
                            events.append, token or Cancellation(), self.db)
        return events

    # 승인한 내용 그대로 보내고 생각 토큰을 포함한 비용과 답변을 남긴다.
    def test_approved(self):
        item = self.preview()
        self.conn.request.assert_not_called()
        self.assertGreater(item["max_cost"], 0)
        self.assertNotIn("secret-key", str(item))
        events = self.send(item["approval"])
        self.assertEqual([e["type"] for e in events], ["START", "CONTEXT_READY", "DELTA", "USAGE", "COMPLETED"])
        self.assertEqual((events[3]["input_tokens"], events[3]["output_tokens"]), (100, 100))
        body = json.loads(self.conn.request.call_args.args[2])
        for part in [body["systemInstruction"]["parts"][0]["text"], body["contents"][0]["parts"][0]["text"]]:
            self.assertIn(part, item["content"])
        self.assertEqual(body["generationConfig"], dict(maxOutputTokens=4096, thinkingConfig=dict(thinkingLevel="low")))
        self.assertEqual(repository.history(self.db, "gemini", MODEL, "방")[0]["answer"], "외부 답")
        self.assertEqual(bridge.handle(dict(action="load", provider="gemini", session="방"), self.db)["rooms"], ["방"])
        self.assertEqual(self.preview("다음")["output_limit"], 4096)

    # 승인이 없거나 확인 뒤에 질문, 대화, 모델이 바뀌면 전송하지 않는다.
    def test_changed_after_approval(self):
        approval = self.preview()["approval"]
        for value, prompt in [(None, "질문"), ("", "질문"), ("0" * 64, "질문"), (approval, "다른 질문")]:
            with self.assertRaises(ValueError):
                self.send(value, prompt)
        with patch.dict(os.environ, GEMINI_MODEL="gemini-other"), self.assertRaises(ValueError):
            self.send(approval)
        self.conn.request.assert_not_called()
        self.send(approval)
        with self.assertRaises(ValueError):
            self.send(approval)
        self.assertEqual(self.conn.request.call_count, 1)

    # 같은 이름의 로컬 대화와 로컬 지침은 미리보기와 전송 내용에 넣지 않는다.
    def test_local_data_stays(self):
        with patch("ra_free.engine.complete", return_value="로컬 비밀 답"):
            chat("ollama", "방", "로컬 비밀 질문", self.db)
        with Session(db_engine(self.db)) as db, db.begin():
            db.add(SystemPrompt(scope="user", content="로컬 비밀 지침"))
        item = self.preview()
        self.assertEqual(item["history"], 0)
        self.send(item["approval"])
        sent = json.loads(self.conn.request.call_args.args[2])
        self.assertNotIn("비밀", item["content"] + json.dumps(sent, ensure_ascii=False))

    # 날짜별 요금을 적용하고 모르는 모델과 누락된 토큰은 비용을 만들지 않는다.
    def test_pricing(self):
        self.assertEqual(pricing.cost("gemini", MODEL, 10**6, 10**6, date(2026, 12, 31)), 4.5)
        self.assertEqual(pricing.cost("gemini", MODEL, 10**6, 10**6, date(2027, 1, 1)), 9.0)
        self.assertIsNone(pricing.cost("gemini", "unknown", 1, 1))
        self.assertIsNone(pricing.cost("gemini", MODEL, None, 1))
        self.send(self.preview()["approval"])
        with patch("ra_free.engine.complete", return_value="답"):
            chat("ollama", "방", "질문", self.db)
        data = bridge.handle(dict(action="cost"), self.db)["cost"]
        self.assertEqual((data["requests"], data["unknown"]), (1, 0))
        self.assertGreater(data["cost"], 0)

    # 답변 없이 한도에 걸려도 사용량은 기록하고 키 오류와 한도 초과를 구분한다.
    def test_errors(self):
        self.respond(dict(candidates=[dict(content={}, finishReason="MAX_TOKENS")],
                          usageMetadata=dict(promptTokenCount=10, thoughtsTokenCount=4096)))
        with self.assertRaises(ProviderError) as caught:
            self.send(self.preview()["approval"])
        self.assertEqual(caught.exception.code, "MODEL_RESPONSE")
        with Session(db_engine(self.db)) as db:
            run = db.query(GenerationRun).one()
            self.assertEqual((run.status, run.output_tokens), ("FAILED", 4096))
        for status, data, code in [(400, dict(error="API_KEY_INVALID secret-key"), "MODEL_AUTH"),
                                   (400, {}, "MODEL_HTTP"), (429, {}, "MODEL_RATE_LIMIT"), (503, {}, "MODEL_BUSY")]:
            self.respond(data, status)
            with self.assertRaises(ProviderError) as caught:
                self.send(self.preview()["approval"])
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(repository.history(self.db, "gemini", MODEL, "방"), [])
        self.assertNotIn("secret-key", "".join(p.read_text("utf8") for p in self.logs.glob("*.log")))

    # 과부하 사유와 설명은 에러 로그에 남기고 응답 원문과 모르는 사유는 남기지 않는다.
    def test_error_log(self):
        for reason in ("UNAVAILABLE", "secret-key"):
            self.respond(dict(error=dict(code=503, message="secret-key 질문", status=reason)), 503)
            with self.assertRaises(ProviderError):
                self.send(self.preview()["approval"])
        text = "".join(p.read_text("utf8") for p in self.logs.glob("error-*.log"))
        rows = [json.loads(line) for line in text.splitlines()]
        self.assertEqual([r.get("reason") for r in rows], ["UNAVAILABLE", None])
        self.assertTrue(all(r["status"] == 503 and "과부하" in r["detail"] for r in rows))
        self.assertNotIn("secret-key", text)
        self.assertNotIn("질문", text)

    # 실제 소켓이 응답을 기다리는 중에 취소해도 바로 끝나고 대화에 저장하지 않는다.
    def test_cancel(self):
        approval, token, times = self.preview()["approval"], Cancellation(), []
        with socket.create_server(("127.0.0.1", 0)) as server:
            # 요청만 받고 응답하지 않는 서버에서 취소한다.
            def hang():
                peer, _ = server.accept()
                with peer:
                    peer.recv(100)
                    times.append(time.monotonic())
                    token.cancel()
                    release.wait(10)

            release = Event()
            thread = Thread(target=hang, daemon=True)
            thread.start()
            slow = HTTPConnection("127.0.0.1", server.getsockname()[1], timeout=10)
            with patch("ra_free.providers.HTTPSConnection", return_value=slow), self.assertRaises(Cancelled):
                self.send(approval, token=token)
            self.assertLess(time.monotonic() - times[0], 2)
            release.set()
            thread.join(5)
        self.assertEqual(repository.history(self.db, "gemini", MODEL, "방"), [])
        data = pricing.summary(self.db)
        self.assertEqual((data["requests"], data["unknown"]), (1, 1))
        self.assertEqual(list(self.logs.glob("error-*.log")), [])

    # 연결하는 동안 취소하면 본문을 보내지 않는다.
    def test_cancel_before_send(self):
        approval, token = self.preview()["approval"], Cancellation()
        self.conn.connect.side_effect = token.cancel
        with self.assertRaises(Cancelled):
            self.send(approval, token=token)
        self.conn.request.assert_not_called()

    # 외부 모델은 정확한 이름으로만 고르고 선택을 저장하지 않는다.
    def test_choice(self):
        for text in ("gemini", MODEL, MODEL + " (외부)", " GEMINI "):
            self.assertEqual(external.match(text), dict(provider="gemini", model=MODEL))
        for text in ("gem", "openai", "flash"):
            self.assertIsNone(external.match(text))
        data = bridge.handle(dict(action="models", model="gemini"), self.db)
        self.assertEqual((data["provider"], data["model"]), ("gemini", MODEL))
        self.assertEqual(bridge.handle(dict(action="load", session="방"), self.db)["model"], "demo")
        os.environ["GEMINI_API_KEY"] = ""
        self.assertEqual(external.choices(), [])
        with self.assertRaises(ValueError):
            bridge.handle(dict(action="load", provider="gemini", session="방"), self.db)

    # 유효기간이 지나거나 만료 시각을 고친 승인, 다른 대화방의 승인은 전송하지 않는다.
    def test_expired(self):
        approval = self.preview()["approval"]
        expires, _, code = approval.partition(".")
        with self.assertRaises(external.ApprovalError):
            self.send(approval, session="다른 방")
        with self.assertRaises(external.ApprovalError):
            self.send(f"{int(expires) + 60000}.{code}")
        with patch("ra_free.external.time", return_value=int(expires) / 1000 + 1), self.assertRaises(external.ApprovalError):
            self.send(approval)
        self.conn.request.assert_not_called()

    # 명령줄은 터미널에서 y를 입력한 경우에만 한 번 전송한다.
    def test_cli(self):
        args = SimpleNamespace(provider="gemini", session="방", prompt="질문", project_id=None)
        stdin = io.StringIO("y\n")
        with patch("main.DB", self.db), patch("sys.stdin", stdin), patch("sys.stdout", io.StringIO()) as out, \
                patch("sys.stderr", io.StringIO()) as err:
            with self.assertRaises(ValueError):
                main.run_external(args)
            stdin.isatty = lambda: True
            for text in ("", "n\n", "yes\n"):
                stdin.seek(0); stdin.truncate(); stdin.write(text); stdin.seek(0)
                main.run_external(args)
            self.conn.request.assert_not_called()
            stdin.seek(0); stdin.truncate(); stdin.write("y\n"); stdin.seek(0)
            main.run_external(args)
        self.assertEqual(self.conn.request.call_count, 1)
        self.assertEqual(out.getvalue(), "외부 답\n")
        self.assertIn("[이번 질문]\n질문", err.getvalue())
        self.assertNotIn("secret-key", err.getvalue())


# API도 미리보기에서 받은 승인으로만 한 번 전송하는지 확인한다.
class ExternalApiTests(unittest.IsolatedAsyncioTestCase):
    setUp = ExternalTests.setUp
    respond = ExternalTests.respond

    # 승인 없음, 변경, 재사용을 막고 정상 승인에는 사용량과 추정 비용을 돌려준다.
    async def test_api(self):
        body = dict(provider="gemini", session="방", prompt="질문")
        app = create_app(self.db)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            self.assertEqual((await client.post("/api/chat", json=body)).status_code, 428)
            item = (await client.post("/api/chat/preview", json=body)).json()
            sent = dict(body, approval=item["approval"])
            self.assertEqual((await client.post("/api/chat", json=dict(sent, prompt="변경"))).status_code, 409)
            self.assertEqual((await client.post("/api/chat", json=dict(sent, task="추가 지시"))).status_code, 409)
            self.conn.request.assert_not_called()
            # 실패한 전송도 과금될 수 있으므로 같은 승인으로 다시 보내지 않는다.
            self.respond({}, 503)
            self.assertEqual((await client.post("/api/chat", json=sent)).status_code, 502)
            self.assertEqual((await client.post("/api/chat", json=sent)).status_code, 409)
            self.assertEqual(self.conn.request.call_count, 1)
            ExternalTests.respond(self, dict(candidates=[dict(content=dict(parts=[dict(text="외부 답")]))],
                                             usageMetadata=dict(promptTokenCount=100, candidatesTokenCount=20)))
            item = (await client.post("/api/chat/preview", json=body)).json()
            reply = (await client.post("/api/chat", json=dict(body, approval=item["approval"]))).json()
            self.assertEqual((reply["answer"], reply["usage"]["output_tokens"]), ("외부 답", 20))
            self.assertGreater(reply["usage"]["estimated_cost"], 0)
            local = dict(provider="ollama", session="방", prompt="질문")
            self.assertEqual((await client.post("/api/chat/preview", json=local)).status_code, 400)


# 실제 연결 없이 모델별 요청 형식을 확인한다.
class ExternalFormatTests(unittest.TestCase):
    setUp = ExternalTests.setUp
    respond = ExternalTests.respond

    # 이전 Gemini 모델에는 지원하지 않는 생각 단계 설정을 보내지 않는다.
    def test_old_model(self):
        complete("gemini", [dict(role="user", content="x")], model="gemini-2.5-flash")
        self.assertNotIn("generationConfig", json.loads(self.conn.request.call_args.args[2]))


if __name__ == "__main__":
    unittest.main()
