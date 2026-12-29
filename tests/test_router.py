"""질문 분류와 로컬 모델 추천 조건, 추천하지 않아야 할 경우를 검증한다."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from ra_free import model_registry as registry
from ra_free.api import create_app
from ra_free.diagnostics import ProviderError
from ra_free.model_router import classify, parameters, recommend


# 설치 목록 한 행을 만든다.
def row(name, size, selectable=True, gigabytes=2):
    return dict(name=name, parameters=size, size=gigabytes * 10**9, selectable=selectable)


ROWS = [row("main:4b", "4.0B"), row("some-coder:3b", "3.0B"), row("tiny:0.6b", "600M"), row("small:1b", "1.2B"),
        row("large:8b", "8.0B", gigabytes=5), row("huge:32b", "32B", gigabytes=20),
        row("cloud:70b", "70B", selectable=False)]


# 모델 호출 없이 규칙과 API 응답을 확인한다.
class RouterTests(unittest.TestCase):
    # 뚜렷한 질문만 분류하고 일반 대화는 추천 대상에서 뺀다.
    def test_classify(self):
        cases = {"이 함수의 버그를 고쳐줘": "code", "def run(x):\n    return x": "code", "Python 코드를 짧게 요약해줘": "code",
                 "두 방식의 장단점을 비교해줘": "deep", "이 문장을 영어로 번역해줘": "light",
                 "안녕하세요": None, "대화 기록은 어디에 저장해?": None, "return policy가 뭐야?": None}
        for question, task in cases.items():
            self.assertEqual(classify(question), task, question)
        self.assertEqual([parameters(dict(parameters=p)) for p in ("4.0B", "595.78M", None, "?")],
                         [4e9, 595.78e6, 0, 0])

    # 종류별로 알맞은 모델을 고르고 너무 크거나 작은 모델과 외부 모델은 제외한다.
    def test_recommend(self):
        for question, name in [("코드 고쳐줘", "some-coder:3b"), ("분석해줘", "large:8b"), ("번역해줘", "small:1b")]:
            self.assertEqual(recommend(ROWS, "main:4b", question)["model"], name)

    # 이미 알맞거나 후보가 없거나 현재 모델을 알 수 없으면 추천하지 않는다.
    def test_silent(self):
        for rows, selected, question in [(ROWS, "some-coder:3b", "코드 고쳐줘"), (ROWS, "large:8b", "분석해줘"),
                                         (ROWS, "small:1b", "번역해줘"), (ROWS, "main:4b", "안녕"),
                                         (ROWS[:1], "main:4b", "코드 고쳐줘"), (ROWS, "none", "코드 고쳐줘")]:
            self.assertIsNone(recommend(rows, selected, question))

    # API가 추천만 반환하고 모델 선택은 바꾸지 않으며 조회 실패도 정상 처리하는지 확인한다.
    def test_api(self):
        base = self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", Path(base) / "logs"))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "main:4b"}, clear=True))
        self.db = Path(base) / "test.db"
        asyncio.run(self.check_api())
        with patch("ra_free.model_registry.installed", side_effect=ProviderError("MODEL_CONNECTION", "실패")):
            self.assertIsNone(registry.suggest(self.db, "코드 고쳐줘"))

    # 실제 경로로 추천을 요청한다.
    async def check_api(self):
        transport = httpx.ASGITransport(app=create_app(self.db))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            with patch("ra_free.model_registry.installed", return_value=ROWS):
                url = "/api/models/local/recommend"
                reply = (await client.post(url, json=dict(prompt="코드 고쳐줘"))).json()
                self.assertEqual(reply["recommendation"]["model"], "some-coder:3b")
                self.assertEqual((await client.post(url, json=dict(prompt=" "))).status_code, 422)
            self.assertEqual((await client.get("/api/models")).json()["models"][0]["model"], "main:4b")


if __name__ == "__main__":
    unittest.main()
