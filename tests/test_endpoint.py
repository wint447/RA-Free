"""Ollama 주소를 한곳에서만 정하고 이 PC 밖으로 연결하지 않는지 검증한다."""
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import desktop_bridge as bridge
from fake_ollama import FakeOllama
from ra_free import model_setup, ollama_endpoint as endpoint
from ra_free.diagnostics import ProviderError
from ra_free.model_registry import installed

ROOT = Path(__file__).resolve().parents[1]


# 환경 변수로 전달된 포트와 상태별 동작을 확인한다.
class EndpointTests(unittest.TestCase):
    # 다른 테스트의 설정이 섞이지 않게 한다.
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for name in ("RA_OLLAMA_PORT", "RA_OLLAMA_MODE"):
            os.environ.pop(name, None)

    def test_address(self):
        self.assertEqual((endpoint.address(), endpoint.url()), (("127.0.0.1", 11434), "http://127.0.0.1:11434"))
        os.environ["RA_OLLAMA_PORT"] = "11500"
        self.assertEqual(endpoint.url(), "http://127.0.0.1:11500")
        for value in ("0", "65536", "-1", "example.com:80", "１２"):
            os.environ["RA_OLLAMA_PORT"] = value
            with self.assertRaises(ValueError):
                endpoint.address()

    # 새 코드가 주소를 직접 적으면 내장 엔진에서 연결되지 않는다.
    def test_single_source(self):
        files = [*(ROOT / "ra_free").rglob("*.py"), ROOT / "desktop_bridge.py", ROOT / "benchmark_rag.py"]
        self.assertEqual([f.name for f in files if "11434" in f.read_text("utf8")], ["ollama_endpoint.py"])

    # 모든 호출이 전달받은 포트로 간다.
    def test_port_is_used(self):
        server = FakeOllama()
        self.addCleanup(server.stop)
        os.environ["RA_OLLAMA_PORT"] = str(server.server_port)
        self.assertTrue(endpoint.answers())
        self.assertEqual(installed(), [])
        bridge.ensure_ollama()

    # 포트가 열려 있어도 Ollama가 아니면 사용하지 않는다.
    def test_other_program(self):
        with socket.create_server(("127.0.0.1", 0)) as other:
            os.environ["RA_OLLAMA_PORT"] = str(other.getsockname()[1])
            self.assertFalse(endpoint.answers(0.3))

    # AIPet이 관리하는 동안에는 Python이 다른 Ollama를 시작하지 않는다.
    def test_managed_engine_is_not_started(self):
        os.environ["RA_OLLAMA_MODE"] = "failed"
        with patch("desktop_bridge.answers", return_value=False), patch("desktop_bridge.time.sleep"), \
                patch("desktop_bridge.subprocess.Popen") as start, self.assertRaises(ProviderError):
            bridge.ensure_ollama()
        start.assert_not_called()
        self.assertEqual(model_setup.offline()["state"], "engine")

    # 기본 위치가 아닌 곳에 설치된 Ollama도 등록 정보로 찾는다.
    def test_registered_location(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        os.environ["LOCALAPPDATA"] = str(folder / "없음")
        with patch.object(endpoint, "registered", return_value=[folder]), patch.object(endpoint.shutil, "which", return_value=None):
            self.assertIsNone(endpoint.command())
            self.assertEqual(model_setup.offline()["state"], "missing")
            (folder / "ollama app.exe").write_text("x")
            self.assertEqual(endpoint.command(), [str(folder / "ollama app.exe")])
            self.assertEqual(model_setup.offline()["state"], "stopped")


if __name__ == "__main__":
    unittest.main()
