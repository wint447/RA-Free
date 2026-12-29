"""실제 소켓의 모의 Gemini 서버로 외부 AI 실시간 출력, 중지, 끊김과 승인을 검증한다."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread, Timer
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from sqlalchemy.orm import Session

import desktop_bridge as bridge
import main
from ra_free import external, pricing
from ra_free.api import create_app
from ra_free.core.cancellation import Cancellation
from ra_free.database import db_engine, repository
from ra_free.database.models import GenerationRun
from ra_free.engine import stream_chat

MODEL = "gemini-3.8-flash"


# 본문 조각 하나를 Gemini 응답 형식으로 만든다.
def chunk(text=None, finish=None, thought=None, usage=None):
    parts = [dict(text=thought, thought=True)] if thought else []
    parts += [dict(text=text)] if text is not None else []
    row = dict(candidates=[dict(content=dict(role="model", parts=parts), **({"finishReason": finish} if finish else {}))])
    return dict(row, usageMetadata=usage) if usage else row


FIRST = dict(promptTokenCount=100, candidatesTokenCount=1, thoughtsTokenCount=30)
TOTAL = dict(promptTokenCount=100, candidatesTokenCount=20, thoughtsTokenCount=30)


# 질문 내용에 따라 정상, 지연, 끊김, 차단 응답을 보낸다.
class Handler(BaseHTTPRequestHandler):
    # 조각을 보낼 때마다 바로 비워 실제 스트리밍처럼 전달한다.
    def frame(self, data):
        self.wfile.write(b"data: " + json.dumps(data, ensure_ascii=False).encode() + b"\r\n\r\n")
        self.wfile.flush()

    # 요청을 기록하고 마지막 질문에 맞는 응답을 만든다.
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, dict(self.headers), body))
        mode = body["contents"][-1]["parts"][0]["text"]
        if mode == "혼잡":
            data = json.dumps(dict(error=dict(status="UNAVAILABLE", message="secret-key"))).encode()
            self.send_response(503)
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.end_headers()
        if mode == "차단":
            return self.frame(dict(promptFeedback=dict(blockReason="SAFETY"), usageMetadata=dict(promptTokenCount=100)))
        if mode == "빈 답":
            return self.frame(chunk(finish="MAX_TOKENS", usage=dict(promptTokenCount=100, thoughtsTokenCount=4096)))
        self.frame(chunk("안녕 \"세계\"\n", thought="숨긴 생각", usage=FIRST))
        if mode in ("대기", "정상"):
            self.server.release.wait(10)
        try:
            if mode == "중간 오류":
                self.frame(dict(error=dict(status="INTERNAL", message="secret-key")))
            elif mode == "안전":
                self.frame(chunk(finish="SAFETY", usage=TOTAL))
            elif mode == "한도":
                self.frame(chunk("끝", "MAX_TOKENS", usage=TOTAL))
            elif mode != "끊김":
                self.frame(chunk("끝", "STOP", usage=TOTAL))
        except OSError:
            self.server.dropped.set()

    # 테스트 출력에 접속 기록을 남기지 않는다.
    def log_message(self, *args):
        pass


# 가짜 키와 임시 DB, 모의 서버로만 연결하는 환경을 만든다.
class StreamCase:
    # 외부 연결이 로컬 모의 서버로만 향하게 한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.logs, self.db = base / "logs", base / "test.db"
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", self.logs))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo", "GEMINI_MODEL": MODEL,
                                                  "GEMINI_API_KEY": "secret-key"}, clear=True))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.calls, self.server.release, self.server.dropped = [], Event(), Event()
        self.server.release.set()
        Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.release.set)
        self.enterContext(patch("ra_free.providers.HTTPSConnection", side_effect=lambda host, timeout:
                                HTTPConnection("127.0.0.1", self.server.server_port, timeout=timeout)))

    # 저장된 외부 대화를 최신순으로 반환한다.
    def history(self):
        return repository.history(self.db, "gemini", MODEL, "방")

    # 마지막 요청의 저장 상태를 반환한다.
    def run_row(self):
        with Session(db_engine(self.db)) as db:
            row = db.query(GenerationRun).one()
            return row.status, row.error_code, row.input_tokens, row.output_tokens, row.partial


# EXE와 명령줄이 쓰는 경로를 확인한다.
class ExternalStreamTests(StreamCase, unittest.TestCase):
    # 확인 창과 같은 순서로 승인을 받아 전송하고 이벤트를 모은다.
    def send(self, prompt, token=None, seen=None, approval=None):
        approval = approval or external.preview(self.db, "gemini", "방", prompt)["approval"]
        events = []

        # 테스트가 특정 이벤트에서 끼어들 수 있게 한다.
        def emit(item):
            events.append(item)
            if seen:
                seen(item)

        bridge.ask_external(dict(provider="gemini", session="방", prompt=prompt, approval=approval),
                            emit, token or Cancellation(), self.db)
        return events

    # 첫 조각은 답변이 끝나기 전에 도착하고, 생각을 뺀 본문과 마지막 사용량만 한 번 저장한다.
    def test_realtime(self):
        self.server.release.clear()
        events = self.send("정상", seen=lambda e: e["type"] == "DELTA" and self.server.release.set())
        self.assertEqual([e["type"] for e in events],
                         ["START", "CONTEXT_READY", "FIRST_TOKEN", "DELTA", "DELTA", "USAGE", "COMPLETED"])
        self.assertEqual((events[5]["input_tokens"], events[5]["output_tokens"]), (100, 50))
        self.assertEqual(events[5]["cost"], pricing.cost("gemini", MODEL, 100, 50))
        self.assertEqual([r["answer"] for r in self.history()], ["안녕 \"세계\"\n끝"])
        path, headers, body = self.server.calls[0]
        self.assertEqual(path, f"/v1beta/models/{MODEL}:streamGenerateContent?alt=sse")
        self.assertNotIn("secret-key", path)
        self.assertEqual(body["generationConfig"], dict(maxOutputTokens=4096, thinkingConfig=dict(thinkingLevel="low")))
        self.assertEqual(len(self.server.calls), 1)

    # 첫 조각 전과 후의 중지는 바로 끝나고 부분 답변을 대화에 넣지 않으며 비용을 미확인으로 남긴다.
    def test_cancel(self):
        self.server.release.clear()
        token, times = Cancellation(), []

        # 첫 조각을 받은 직후 다른 스레드에서 중지한다.
        def stop(item):
            if item["type"] == "DELTA":
                times.append(monotonic())
                Timer(0.1, token.cancel).start()

        events = self.send("대기", token, stop)
        self.assertLess(monotonic() - times[0], 2)
        self.assertEqual(events[-1]["type"], "CANCELLED")
        self.assertEqual(self.history(), [])
        self.assertEqual(self.run_row(), ("CANCELLED", None, None, None, "안녕 \"세계\"\n"))
        self.assertEqual(pricing.summary(self.db)["unknown"], 1)
        self.assertEqual(list(self.logs.glob("error-*.log")), [])
        self.server.release.set()
        self.assertEqual(self.send("다시")[-1]["type"], "COMPLETED")
        self.assertNotIn("대기", str(self.server.calls[-1][2]))

    # 끊김, 차단, 빈 답, 서버 오류를 구분하고 원문과 키를 노출하지 않는다.
    def test_failures(self):
        for mode, code in [("끊김", "MODEL_INTERRUPTED"), ("안전", "MODEL_RESPONSE"), ("차단", "MODEL_RESPONSE"),
                           ("빈 답", "MODEL_RESPONSE"), ("중간 오류", "MODEL_HTTP"), ("혼잡", "MODEL_BUSY")]:
            with self.subTest(mode):
                events = self.send(mode)
                self.assertEqual((events[-1]["type"], events[-1]["code"]), ("ERROR", code))
                self.assertIn(code, bridge.GUIDE)
                self.assertNotIn("secret-key", str(events))
        self.assertEqual(self.history(), [])
        with Session(db_engine(self.db)) as db:
            rows = [(r.output_tokens, r.status) for r in db.query(GenerationRun).order_by(GenerationRun.created_at)]
        self.assertEqual(rows, [(None, "FAILED"), (50, "FAILED"), (0, "FAILED"), (4096, "FAILED"),
                                (None, "FAILED"), (None, "FAILED")])
        text = "".join(p.read_text("utf8") for p in self.logs.glob("*.log"))
        self.assertIn("UNAVAILABLE", text)
        self.assertNotIn("secret-key", text)
        self.assertEqual(self.send("한도")[-1]["finish_reason"], "length")

    # 승인이 없거나 내용이 바뀐 요청은 연결하지 않는다.
    def test_approval(self):
        events = self.send("변경", approval=external.preview(self.db, "gemini", "방", "정상")["approval"])
        self.assertEqual((events[-1]["type"], events[-1]["code"]), ("ERROR", "APPROVAL"))
        events = list(stream_chat("gemini", "방", "정상", self.db))
        self.assertEqual(events[-1]["code"], "APPROVAL")
        self.assertEqual(list(stream_chat("openai", "방", "정상", self.db))[-1]["code"], "STREAM_UNSUPPORTED")
        self.assertEqual(self.server.calls, [])

    # 명령줄 스트리밍도 y를 입력해야 전송하고 사용량을 표시한다.
    def test_cli(self):
        args = SimpleNamespace(provider="gemini", session="방", prompt="정상", project_id=None)
        for answer, calls in (("n\n", 0), ("y\n", 1)):
            stdin = io.StringIO(answer)
            stdin.isatty = lambda: True
            with patch("main.DB", self.db), patch("sys.stdin", stdin), patch("sys.stdout", io.StringIO()) as out, \
                    patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(main.run_stream(args), 0)
            self.assertEqual(len(self.server.calls), calls)
        self.assertIn("끝", out.getvalue())
        self.assertIn("출력 50토큰", err.getvalue())


# HTTP API의 스트리밍 경로를 확인한다.
class ExternalSseTests(StreamCase, unittest.IsolatedAsyncioTestCase):
    # 승인 없이는 거절하고 받은 승인으로 한 번만 실시간 답변을 보낸다.
    async def test_sse(self):
        body = dict(provider="gemini", session="방", prompt="정상")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.db)),
                                     base_url="http://127.0.0.1") as client:
            self.assertEqual((await client.post("/api/chat/stream", json=body)).status_code, 428)
            approval = (await client.post("/api/chat/preview", json=body)).json()["approval"]
            results = []
            for _ in range(2):
                reply = await client.post("/api/chat/stream", json=dict(body, approval=approval))
                results.append([json.loads(line[6:]) for line in reply.text.split("\n\n") if line])
        self.assertEqual(results[0][-1]["type"], "COMPLETED")
        self.assertGreater(results[0][-2]["cost"], 0)
        self.assertEqual((results[1][-1]["type"], results[1][-1]["code"]), ("ERROR", "APPROVAL"))
        self.assertEqual(len(self.server.calls), 1)


if __name__ == "__main__":
    unittest.main()
