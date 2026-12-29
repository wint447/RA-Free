import io
import json
import os
import http.client
from socket import socket
from ra_free.ollama_stream import StreamSocket
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

from ra_free.database import repository
from ra_free.database import db_engine, initialize
from ra_free.database.repositories.runs import Run
from ra_free.ollama_config import options
from time import monotonic
from ra_free.engine import Cancellation, stream_chat


# HTTP 본문의 행 구분과 종료 처리를 메모리에서 재현한다.
class Response(io.BytesIO):
    status = 200


# 실시간 응답 순서와 취소·오류 시 저장 차단을 검증한다.
class StreamTests(unittest.TestCase):
    # 실제 모델과 운영 DB를 사용하지 않는 테스트 환경을 만든다.
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = root / "test.db"
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", root))
        self.enterContext(patch.dict(os.environ, OLLAMA_MODEL="demo"))
        self.conn = self.enterContext(patch("ra_free.ollama_stream.HTTPConnection")).return_value
        self.enterContext(patch("ra_free.ollama_stream.StreamSocket"))
        self.first = b'{"message":{"content":"Hi"},"done":false}\n'

    # 요청 상태와 통계 기록을 검사한다.
    def latest(self):
        with db_engine(self.db).connect() as conn:
            return conn.exec_driver_sql("SELECT * FROM generation_runs ORDER BY rowid DESC LIMIT 1").mappings().one()

    # 실행 중인 다른 창을 유지하고 종료된 프로세스의 기록만 복구한다.
    def test_recovery(self):
        initialize(self.db)
        scope = ("ollama", "demo", "room")
        run = Run(self.db, "orphan", scope, None, "stream", monotonic())
        run.checkpoint("partial")
        initialize(self.db)
        self.assertEqual(self.latest()["status"], "GENERATING")
        with patch("ra_free.database.repositories.runs.alive", return_value=False):
            initialize(self.db)
        self.assertEqual(self.latest()["status"], "INTERRUPTED")
        self.assertEqual(self.latest()["partial"], "partial")
        self.assertEqual(repository.sessions(self.db, 10, 0), [])

    # 유지 시간은 양수 시간 단위, 즉시 해제, 무기한만 허용한다.
    def test_keep_alive(self):
        for value, expected in [("30m","30m"), ("0",0), ("-1",-1)]:
            with patch.dict(os.environ, RA_KEEP_ALIVE=value):
                self.assertEqual(options(None)["keep_alive"], expected)
        with patch.dict(os.environ, RA_KEEP_ALIVE="bad"):
            with self.assertRaises(ValueError):
                options(None)

    # 테스트 전용 세션에서 이벤트를 생성한다.
    def run_chat(self, cancel=None):
        return stream_chat("ollama", "test", "hello", self.db, cancel=cancel)

    # 마지막 행의 본문과 통계까지 반영하고 한 번만 저장한다.
    def test_success(self):
        last = dict(message=dict(content=" 안녕"), done=True, done_reason="stop",
                    prompt_eval_count=5, eval_count=2, eval_duration=100000000)
        response = Response(self.first + json.dumps(last).encode())
        self.conn.getresponse.return_value = response
        events = list(self.run_chat())
        self.assertEqual([e["type"] for e in events], [
            "START", "CONTEXT_READY", "FIRST_TOKEN", "DELTA", "DELTA", "USAGE", "COMPLETED"])
        self.assertEqual(len({e["request_id"] for e in events}), 1)
        self.assertEqual(events[-2]["tokens_per_second"], 20)
        self.assertTrue(json.loads(self.conn.request.call_args.args[2])["stream"])
        rows = repository.history(self.db, "ollama", "demo", "test")
        self.assertEqual([r["answer"] for r in rows], ["Hi 안녕"])
        self.assertTrue(response.closed)
        row = self.latest()
        self.assertEqual(row["status"], "COMPLETED")
        self.assertIsNone(row["partial"])
        self.assertEqual(row["tokens_per_second"], 20)
        self.assertEqual(row["request_id"], events[0]["request_id"])
        self.assertIsNotNone(row["message_id"])

    # 연결 끊김, 오류 행, 빈 답변, 잘못된 JSON은 미완성으로 처리한다.
    def test_incomplete(self):
        for data, code in [(self.first, "STREAM_INTERRUPTED"),
                           (self.first + b'{"error":"bad"}', "STREAM_MODEL"),
                           (b'{"done":true}', "STREAM_INVALID_RESPONSE"),
                           (b'{bad', "STREAM_INVALID_RESPONSE")]:
            self.conn.getresponse.return_value = Response(data)
            events = list(self.run_chat())
            self.assertEqual(events[-1]["type"], "ERROR")
            self.assertEqual(events[-1]["code"], code)
            self.assertEqual(self.latest()["status"], "FAILED")
            self.assertEqual(self.latest()["error_code"], code)
        self.assertEqual(repository.sessions(self.db, 10, 0), [])

    # 응답을 기다리는 소켓이 취소 요청으로 즉시 해제되는지 확인한다.
    def test_cancel_during_wait(self):
        server = self.enterContext(socket())
        server.bind(("127.0.0.1", 0))
        server.listen()
        waiting = Event()

        # 실제 수신 코드를 테스트 전용 로컬 서버로 연결한다.
        class LocalSocket(StreamSocket):
            # 테스트 전용 포트에 연결한다.
            def connect(self, address):
                super().connect(server.getsockname())

            # HTTP 수신 대기 진입을 테스트 스레드에 알린다.
            def recv_into(self, *args):
                waiting.set()
                return super().recv_into(*args)

        self.enterContext(patch("ra_free.ollama_stream.StreamSocket", LocalSocket))
        self.enterContext(patch("ra_free.ollama_stream.HTTPConnection", http.client.HTTPConnection))
        token = Cancellation()
        events = []
        worker = Thread(target=lambda: events.extend(self.run_chat(token)), daemon=True)
        worker.start()
        self.assertTrue(waiting.wait(5))
        self.assertTrue(token.cancel())
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(events[-1]["type"], "CANCELLED")
        self.assertEqual(repository.sessions(self.db, 10, 0), [])

    # 소비자가 중간 종료할 때 HTTP 응답과 연결을 해제한다.
    def test_close(self):
        response = Response(self.first)
        self.conn.getresponse.return_value = response
        events = self.run_chat()
        for item in events:
            if item["type"] == "DELTA":
                break
        events.close()
        self.assertEqual(self.latest()["status"], "CANCELLED")
        self.assertEqual(self.latest()["partial"], "Hi")
        self.assertTrue(response.closed)
        self.conn.close.assert_called_once()
        self.assertEqual(repository.sessions(self.db, 10, 0), [])

    # DB 저장 오류와 정상 완료를 구분한다.
    def test_storage_failure(self):
        self.conn.getresponse.return_value = Response(self.first + b'{"done":true}')
        with patch.object(repository, "save", side_effect=OSError("private")):
            events = list(self.run_chat())
        self.assertEqual(events[-1]["type"], "ERROR")
        self.assertNotIn("private", str(events))
