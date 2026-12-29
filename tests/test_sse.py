from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

import uvicorn
from fake_ollama import TEXT, FakeOllama
from ra_free.api import create_app
from ra_free.database import db_engine, repository
from ra_free.ollama_stream import StreamSocket


# 실제 HTTP 소켓에서 SSE 전송, 취소와 세션 점유를 검증한다.
class SseTests(unittest.TestCase):
    # 임시 DB와 모의 Ollama를 사용하는 로컬 서버를 시작한다.
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.db = self.root / "test.db"
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", self.root / "logs"))
        self.enterContext(patch.dict(os.environ, OLLAMA_MODEL="demo"))
        self.model = FakeOllama()
        self.addCleanup(self.model.stop)
        self.enterContext(patch.object(StreamSocket, "connect", lambda sock, address:
                                       socket.socket.connect(sock, self.model.server_address)))
        self.server = uvicorn.Server(uvicorn.Config(create_app(self.db), port=0, log_config=None,
                                                    access_log=False, lifespan="off"))
        thread = Thread(target=self.server.run, daemon=True)
        thread.start()
        self.wait(lambda: self.server.started)
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        self.addCleanup(thread.join, 5)
        self.addCleanup(setattr, self.server, "should_exit", True)
        self.addCleanup(self.model.release.set)

    # 조건이 충족될 때까지 짧게 기다린다.
    def wait(self, check, timeout=5):
        limit = monotonic() + timeout
        while not check():
            self.assertLess(monotonic(), limit, "대기 시간 초과")
            sleep(0.02)

    # POST 요청을 보내고 연결과 응답을 반환한다.
    def post(self, path, **body):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
        return conn, conn.getresponse()

    # 스트리밍 채팅을 시작한다.
    def chat(self, prompt, session="room", **extra):
        return self.post("/api/chat/stream", **dict(dict(provider="ollama", session=session,
                                                        prompt=prompt), **extra))

    # 프레임 형식을 검사하며 이벤트를 하나 읽는다.
    def read(self, response):
        line = response.readline()
        if not line:
            return None
        self.assertTrue(line.startswith(b"data: "))
        self.assertEqual(response.readline(), b"\n")
        return json.loads(line[6:])

    # 지정한 종류가 나올 때까지 이벤트를 읽는다.
    def until(self, response, kind):
        while (item := self.read(response))["type"] != kind:
            pass
        return item

    # 연결 종료까지 남은 이벤트를 모두 읽는다.
    def rest(self, response):
        return list(iter(lambda: self.read(response), None))

    # 가장 최근 요청의 저장 상태를 읽는다.
    def latest(self):
        with db_engine(self.db).connect() as conn:
            return conn.exec_driver_sql(
                "SELECT * FROM generation_runs ORDER BY rowid DESC LIMIT 1").mappings().one()

    # 대화방에 저장된 질문과 답변을 조회한다.
    def history(self, session="room"):
        return repository.history(self.db, "ollama", "demo", session)

    # 문자 보존, 종료 이벤트, 요청 ID, 단일 저장과 로그 구분을 확인한다.
    def test_complete(self):
        _, response = self.chat("ask")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"], "text/event-stream; charset=utf-8")
        self.assertIn("no-cache", response.headers["Cache-Control"])
        self.assertEqual(response.headers["X-Accel-Buffering"], "no")
        events = self.rest(response)
        self.assertEqual("".join(e.get("content", "") for e in events), TEXT)
        self.assertEqual([e["type"] for e in events if e["type"] != "DELTA"],
                         ["START", "CONTEXT_READY", "FIRST_TOKEN", "USAGE", "COMPLETED"])
        rid = response.headers["X-Request-ID"]
        self.assertEqual({e["request_id"] for e in events}, {rid})
        self.assertEqual(self.latest()["request_id"], rid)
        self.assertEqual([(r["prompt"], r["answer"]) for r in self.history()], [("ask", TEXT)])
        rows = [json.loads(x) for f in (self.root / "logs").glob("*.log")
                for x in f.read_text("utf8").splitlines()]
        names = [r["event"] for r in rows if r["request_id"] == rid]
        self.assertIn("http.headers", names)
        self.assertIn("stream.completed", names)

    # 첫 본문이 종료 전에 도착하고 같은 방만 409로 거절하는지 확인한다.
    def test_live_and_conflict(self):
        _, first = self.chat("hold")
        self.assertEqual(self.until(first, "DELTA")["content"], TEXT[0])
        self.assertFalse(self.model.release.is_set())
        for path in ("/api/chat", "/api/chat/stream"):
            self.assertEqual(self.post(path, provider="ollama", session="room", prompt="x")[1].status, 409)
        self.assertEqual(self.rest(self.chat("ask", "other")[1])[-1]["type"], "COMPLETED")
        self.model.release.set()
        self.assertEqual(self.rest(first)[-1]["type"], "COMPLETED")
        self.assertEqual(self.rest(self.chat("ask")[1])[-1]["type"], "COMPLETED")

    # 일반 요청이 점유한 방에서도 스트리밍을 거절한다.
    def test_normal_blocks_stream(self):
        entered, leave = Event(), Event()

        # 일반 응답을 테스트가 허용할 때까지 지연한다.
        def slow(*args, **kwargs):
            entered.set()
            leave.wait(5)
            return "답변"

        self.enterContext(patch("ra_free.engine.complete", slow))
        self.addCleanup(leave.set)
        result = []
        worker = Thread(target=lambda: result.append(self.post(
            "/api/chat", provider="ollama", session="room", prompt="x")[1].status))
        worker.start()
        self.assertTrue(entered.wait(5))
        self.assertEqual(self.chat("ask")[1].status, 409)
        leave.set()
        worker.join(5)
        self.assertEqual(result, [200])

    # 첫 응답 전과 본문 수신 후 취소하고 바로 같은 방에서 다시 요청한다.
    def test_cancel(self):
        for mode, partial in (("before", None), ("hold", TEXT[0])):
            self.model.waiting.clear()
            _, response = self.chat("discard " + mode)
            rid = response.headers["X-Request-ID"]
            self.assertTrue(self.model.waiting.wait(5))
            if partial:
                self.until(response, "DELTA")
            url = f"/api/chat/stream/{rid}/cancel"
            self.assertEqual(self.post(url)[1].status, 202)
            events = self.rest(response)
            self.assertEqual([e["type"] for e in events if e["type"] in
                              ("CANCELLED", "COMPLETED", "ERROR")], ["CANCELLED"])
            self.assertEqual(self.latest()["status"], "CANCELLED")
            self.assertEqual(self.latest()["partial"], partial)
            self.assertEqual(self.post(url)[1].status, 404)
            self.assertEqual(self.rest(self.chat("ask")[1])[-1]["type"], "COMPLETED")
            self.assertNotIn("discard", str(self.model.bodies[-1]))
        self.assertEqual([r["prompt"] for r in self.history()], ["ask", "ask"])

    # 저장이 시작된 뒤의 취소는 409로 구분하고 답변을 보존한다.
    def test_late_cancel(self):
        entered, leave, save = Event(), Event(), repository.save

        # 저장 직전에 테스트의 취소 요청을 기다린다.
        def slow(*args, **kwargs):
            entered.set()
            leave.wait(5)
            return save(*args, **kwargs)

        self.enterContext(patch.object(repository, "save", slow))
        self.addCleanup(leave.set)
        _, response = self.chat("ask")
        self.assertTrue(entered.wait(5))
        url = f"/api/chat/stream/{response.headers['X-Request-ID']}/cancel"
        self.assertEqual(self.post(url)[1].status, 409)
        leave.set()
        self.assertEqual(self.rest(response)[-1]["type"], "COMPLETED")
        self.assertEqual(len(self.history()), 1)

    # 클라이언트가 연결을 끊으면 첫 응답 전후 모두 생성을 중단한다.
    def test_disconnect(self):
        for mode in ("before", "hold"):
            self.model.waiting.clear()
            conn, response = self.chat(mode)
            self.assertTrue(self.model.waiting.wait(5))
            response.close()
            conn.close()
            self.wait(lambda: self.latest()["status"] == "CANCELLED", 3)
            self.assertEqual(self.rest(self.chat("ask")[1])[-1]["type"], "COMPLETED")

    # 잘린 응답, 모델 오류, 없는 모델과 출력 한도를 구분한다.
    def test_failures(self):
        for mode, code in (("cut", "STREAM_INVALID_RESPONSE"), ("fail", "STREAM_MODEL"),
                           ("missing", "MODEL_NOT_FOUND")):
            events = self.rest(self.chat(mode)[1])
            self.assertEqual((events[-1]["type"], events[-1]["code"]), ("ERROR", code))
            self.assertNotIn("private", str(events))
        self.assertEqual(self.history(), [])
        self.assertEqual(self.rest(self.chat("limit")[1])[-1]["finish_reason"], "length")

    # 전송 전 검증과 전송 후 프로젝트 오류, 알 수 없는 취소 ID를 확인한다.
    def test_rejections(self):
        self.assertEqual(self.chat("x", provider="openai")[1].status, 400)
        self.assertEqual(self.chat(" ")[1].status, 422)
        self.assertEqual(self.post("/api/chat/stream/nothing/cancel")[1].status, 404)
        with patch.dict(os.environ, OLLAMA_MODEL=""):
            self.assertEqual(self.chat("x")[1].status, 503)
        self.assertEqual(self.rest(self.chat("x", project_id=999)[1])[-1]["code"], "LOOKUP")
        self.assertEqual(self.model.bodies, [])


if __name__ == "__main__":
    unittest.main()
