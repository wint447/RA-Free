"""모델별 토큰 보정, 최대 길이 제한, 한도 변경과 실패 시 동작을 검증한다."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy.orm import Session

from ra_free import model_limits as limits
from ra_free.core.context_manager import load_budget
from ra_free.core.token_manager import Budget, count_tokens
from ra_free.database import db_engine, repository
from ra_free.diagnostics import ProviderError
from ra_free.engine import chat
from ra_free.ollama_config import preload


# 설치 정보와 토큰 측정 응답을 바꿔 가며 모델별 한도를 검증한다.
class LimitTests(unittest.TestCase):
    # 임시 DB와 추정값보다 토큰을 두 배로 세는 모델을 준비한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo", "OPENAI_MODEL": "remote",
                                                  "OPENAI_API_KEY": "dummy"}, clear=True))
        self.db = base / "test.db"
        self.info = dict(name="demo:latest", context_length=8192, digest="v1")
        self.enterContext(patch("ra_free.model_limits.installed", side_effect=lambda: [self.info]))
        self.request = self.enterContext(patch("ra_free.model_limits.request", side_effect=self.reply))
        # 사전 로딩은 항상 성공한 것으로 처리한다.
        conn = self.enterContext(patch("ra_free.ollama_config.HTTPConnection")).return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read.side_effect = lambda *args: json.dumps(dict(done=True)).encode()
        self.conn = conn
        repository.ensure_ready(self.db)

    # 측정과 메모리 조회 요청에 정해진 값을 반환한다.
    def reply(self, method, path, body=None):
        if path == "/api/ps":
            return dict(models=[dict(name="demo:latest", size=100, size_vram=66)])
        return dict(prompt_eval_count=2 * count_tokens(body["prompt"]))

    # 현재 모델에 적용되는 예산을 읽는다.
    def budget(self, provider="ollama", name="demo"):
        with Session(db_engine(self.db)) as db:
            return load_budget(db, provider, name)

    # 측정 요청에 보낸 본문만 모은다.
    def measured(self):
        return [c.args[2] for c in self.request.call_args_list if c.args[1] == "/api/generate"]

    # 처음 준비할 때만 측정하고 모델 파일이 바뀌면 다시 측정한다.
    def test_calibrate_once(self):
        self.assertEqual(self.budget().scale, 1.0)
        self.assertEqual(preload(self.db)["gpu"], 66)
        self.assertEqual(self.budget().scale, 2.4)
        self.assertEqual(self.budget().count("가" * 10), 24)
        count = len(limits.SAMPLES)
        self.assertEqual(len(self.measured()), count)
        self.assertEqual({b["options"]["num_ctx"] for b in self.measured()}, {4096})
        preload(self.db)
        self.assertEqual(len(self.measured()), count)
        self.info["digest"] = "v2"
        preload(self.db)
        self.assertEqual(len(self.measured()), count * 2)

    # 측정에 실패해도 모델 준비는 성공하고 다음 준비에서 다시 시도한다.
    def test_calibration_failure(self):
        self.request.side_effect = ProviderError("MODEL_HTTP", "실패", 500)
        self.assertIsNone(preload(self.db)["gpu"])
        self.assertEqual(self.budget().scale, 1.0)
        self.request.side_effect = self.reply
        preload(self.db)
        self.assertEqual(self.budget().scale, 2.4)

    # 모델이 지원하는 길이를 넘는 기존 설정은 줄여서 적용하고 새 설정은 거절한다.
    def test_model_maximum(self):
        limits.change_current(self.db, 8192, 2000)
        self.assertEqual((self.budget().context, self.budget().output), (8192, 2000))
        self.info["context_length"] = 2048
        preload(self.db)
        self.assertEqual((self.budget().context, self.budget().output), (2048, 1024))
        for args in [(4096, 512), (400, 100), (2048, 2000), (2048, 0)]:
            with self.assertRaises(ValueError):
                limits.change_current(self.db, *args)
        limits.change_current(self.db, reset=True)
        data = limits.overview(self.db)
        self.assertEqual((data["context"], data["output"], data["max_context"]), (2048, 1024, 2048))

    # 전체 한도만 바꾸면 답변 한도를 유지하고 다음 요청에 바로 적용한다.
    def test_change_applies(self):
        limits.change_current(self.db, 6000)
        self.assertEqual((self.budget().context, self.budget().output), (6000, 1024))
        with patch("ra_free.engine.complete", return_value="답") as send:
            chat("ollama", "방", "질문", self.db)
        self.assertEqual(send.call_args.kwargs["budget"].context, 6000)

    # 실제 입력이 추정보다 많을 때만 보정값을 올리고 외부 제공자는 바꾸지 않는다.
    def test_learn(self):
        # 사용량을 지정한 값으로 보고하는 모델을 흉내 낸다.
        def fake(tokens):
            def run(*args, usage=None, **kw):
                usage.update(input_tokens=tokens, output_tokens=1)
                return "답"
            return patch("ra_free.engine.complete", side_effect=run)

        with fake(5):
            chat("ollama", "방", "질문", self.db)
        self.assertEqual(self.budget().scale, 1.0)
        with fake(400):
            chat("ollama", "다른 방", "질문", self.db)
            chat("openai", "방", "질문", self.db)
        self.assertGreater(self.budget().scale, 1.0)
        self.assertEqual(self.budget("openai", "remote").scale, 1.0)
        self.assertEqual(Budget(scale=3.0).count("가"), 3)

    # 채팅 창의 한도 조회와 변경, 잘못된 값을 확인한다.
    def test_bridge(self):
        import desktop_bridge as bridge
        self.enterContext(patch("desktop_bridge.ensure_ollama"))
        data = bridge.handle(dict(action="limits"), self.db)["limits"]
        self.assertEqual((data["context"], data["measured"], data["gpu"]), (4096, False, 66))
        data = bridge.handle(dict(action="limits", context=8192, output=2048), self.db)["limits"]
        self.assertEqual((data["context"], data["output"]), (8192, 2048))
        for value in ("8192", True, 9000):
            with self.assertRaises(ValueError):
                bridge.handle(dict(action="limits", context=value), self.db)
        self.assertEqual(bridge.handle(dict(action="limits", reset=True), self.db)["limits"]["context"], 4096)


if __name__ == "__main__":
    unittest.main()
