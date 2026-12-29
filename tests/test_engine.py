import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from ra_free.engine import chat
from ra_free.providers import complete, settings
from ra_free.core.token_manager import Budget


# 제공자 통신과 대화 기록 분리를 검증한다.
@patch.dict(os.environ, dict(OLLAMA_MODEL="local", OPENAI_MODEL="remote",
    OPENAI_API_KEY="dummy", GEMINI_MODEL="g", GEMINI_API_KEY="dummy",
    ANTHROPIC_MODEL="a", ANTHROPIC_API_KEY="dummy"), clear=True)
class Tests(unittest.TestCase):
    # 테스트용 이벤트가 운영 로그와 섞이지 않게 분리한다.
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", Path(folder)))

    # 30일이 지난 전용 로그만 정리하고 기록 불가 시에도 진행한다.
    def test_retention(self):
        from ra_free import diagnostics
        old = diagnostics.LOG_DIR / "error-2000-01-01.log"
        other = diagnostics.LOG_DIR / "manual.log"
        old.touch()
        other.touch()
        diagnostics.event("check")
        self.assertFalse(old.exists())
        self.assertTrue(other.exists())
        with patch("ra_free.diagnostics.LOG_DIR", other):
            diagnostics.event("check")

    # 외부 API 키 누락과 로컬 모델 설정 처리를 확인한다.
    def test_config(self):
        del os.environ["OPENAI_API_KEY"]
        with self.assertRaises(ValueError):
            settings("openai")
        self.assertEqual(settings("ollama"), ("local", ""))

    # 모의 HTTP 응답으로 제공자별 요청 형식과 답변 추출을 검증한다.
    @patch("ra_free.providers.HTTPSConnection")
    @patch("ra_free.providers.HTTPConnection")
    def test_protocols(self, local, remote):
        msg = {"content": "답변"}
        for name, response in [
            ("ollama", {"message": msg}),
            ("openai", {"choices": [{"message": msg}]}),
            ("anthropic", {"content": [{"type":"text","text":"답변"}]}),
            ("gemini", {"candidates":[{"content":{"parts":[{"text":"답변"}]}}]})
        ]:
            conn = (local if name == "ollama" else remote).return_value
            reply = io.BytesIO(json.dumps(response).encode())
            reply.status = 200
            conn.getresponse.return_value = reply
            turns = [{"role":"system","content":"rule"}, {"role":"user","content":"질문"}]
            self.assertEqual(complete(name, turns, budget=Budget()), "답변")
            _, path, body, headers = conn.request.call_args.args
            self.assertIn("contents" if name == "gemini" else "messages", json.loads(body))
            data = json.loads(body)
            if name == "anthropic":
                self.assertEqual(data["system"], "rule")
                self.assertEqual(data["messages"], turns[1:])
            if name == "gemini":
                self.assertEqual(len(data["contents"]), 1)
                self.assertEqual(data["systemInstruction"]["parts"][0]["text"], "rule")
            if name == "ollama":
                self.assertEqual(data["options"], dict(num_ctx=4096, num_predict=1024))
                self.assertEqual(path, "/api/chat")
                self.assertEqual(list(headers), ["Content-Type"])

    # 로컬 연결 실패 시 외부 API를 호출하지 않는지 확인한다.
    @patch("ra_free.providers.HTTPSConnection")
    @patch("ra_free.providers.HTTPConnection")
    def test_no_fallback(self, local, remote):
        local.return_value.request.side_effect = ConnectionError()
        with self.assertRaises(RuntimeError):
            complete("ollama", [])
        remote.assert_not_called()

    # 로컬 모델끼리는 대화를 잇고 제공자, 외부 모델, 세션별로는 분리하는지 확인한다.
    @patch("ra_free.engine.complete", return_value="ok")
    def test_memory(self, send):
        with TemporaryDirectory() as folder:
            db = Path(folder) / "test.db"
            chat("ollama", "a", "private", db)
            chat("ollama", "a", "again", db)
            self.assertEqual(len(send.call_args.args[1]), 4)
            for provider, session in [("openai","a"), ("ollama","b")]:
                chat(provider, session, "new", db)
                self.assertEqual(len(send.call_args.args[1]), 2)
            os.environ["OLLAMA_MODEL"] = "other"
            chat("ollama", "a", "new", db)
            self.assertEqual(len(send.call_args.args[1]), 6)
            os.environ["OPENAI_MODEL"] = "other"
            chat("openai", "a", "new", db)
            self.assertEqual(len(send.call_args.args[1]), 2)
