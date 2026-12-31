"""연결 진단이 일부 실패에도 끝까지 검사하고 접속 정보를 숨기는지 검증한다."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import desktop_bridge as bridge
from ra_free import health
from ra_free.diagnostics import ProviderError


# 설치 모델 한 건을 만든다.
def model(name, selectable=True):
    return dict(name=name, selectable=selectable)


# 임시 DB와 고정된 설치 목록으로 진단 결과를 확인한다.
class HealthTests(unittest.TestCase):
    # 외부 키가 없는 환경과 임시 저장소를 준비한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL": "demo"}, clear=True))
        # PC마다 다른 사양 대신 정상 결과를 고정한다.
        self.enterContext(patch("ra_free.environment.machine", return_value=[
            health.row(name, "ok", "") for name in ("Windows", "메모리", "그래픽카드", "저장 공간")]))
        self.db = base / "test.db"

    # 진단을 실행해 이름별 상태로 바꾼다.
    def check(self, rows):
        source = dict(side_effect=rows) if isinstance(rows, Exception) else dict(return_value=rows)
        with patch("ra_free.model_registry.installed", **source):
            result = bridge.handle(dict(action="health"), self.db)
        return result, {item["name"]: item["state"] for item in result["checks"]}

    # 모두 준비되면 정상이고 선택 가능한 모델만 목록에 넣는다.
    def test_ready(self):
        with patch("ra_free.environment.Path.home", side_effect=RuntimeError):
            result, states = self.check([model("demo:latest"), model(health.VECTOR_MODEL, False)])
        self.assertEqual(states, {"Ollama": "ok", "대화 모델": "ok", "검색용 모델": "ok", "대화 저장소": "ok",
                                  "프로젝트 색인": "warn", "Windows": "ok", "메모리": "ok", "그래픽카드": "ok",
                                  "저장 공간": "ok", "외부 AI": "ok"})
        self.assertEqual(result["setup"]["storage"], "위치 확인 불가")
        self.assertEqual((result["model"], result["names"]), ("demo:latest", ["demo:latest"]))

    # 선택한 모델이 없으면 실패, 검색용 모델이 없으면 주의로 구분한다.
    def test_missing_models(self):
        states = self.check([model("other:1b")])[1]
        self.assertEqual((states["대화 모델"], states["검색용 모델"]), ("fail", "warn"))

    # Ollama가 꺼져 있어도 DB는 계속 검사한다.
    def test_ollama_down(self):
        result, states = self.check(ProviderError("MODEL_CONNECTION", "연결 실패"))
        self.assertEqual((states["Ollama"], states["대화 저장소"], result["names"]), ("fail", "ok", []))

    # DB 오류의 원문과 API 키는 결과와 로그에 남기지 않는다.
    def test_hides_secrets(self):
        with patch("ra_free.health.repository.ensure_ready", side_effect=OSError("password=private")), \
                patch.dict(os.environ, {"GEMINI_MODEL": "demo-pro", "GEMINI_API_KEY": "secret-key"}):
            result, states = self.check([model("demo:latest")])
        self.assertEqual((states["대화 저장소"], states["대화 모델"]), ("fail", "ok"))
        text = json.dumps(result, ensure_ascii=False)
        logs = "".join(p.read_text(encoding="utf8") for p in (self.db.parent / "logs").glob("*.log"))
        for secret in ("private", "secret-key"):
            self.assertNotIn(secret, text + logs)
        self.assertIn("demo-pro", text)
