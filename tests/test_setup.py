"""첫 실행의 모델 준비 판단, 추천 모델 내려받기와 중지를 모의 Ollama로 검증한다."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import desktop_bridge as bridge
from fake_ollama import FakeOllama
from ra_free import model_setup
from ra_free.core.cancellation import Cancellation, Cancelled
from ra_free.diagnostics import ProviderError
from ra_free.ollama_stream import StreamSocket
from ra_free.providers import local_model

NAME = model_setup.CATALOG[0]["name"]


# 설치 목록에 넣을 대화 모델 한 건을 만든다.
def model(name):
    return dict(name=name, size=10**9, capabilities=["completion"], details=dict(context_length=8192))


# 아무 모델도 고르지 않은 새 DB에서 시작한다.
class SetupTests(unittest.TestCase):
    # 임시 DB와 모의 서버를 연결한다.
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.enterContext(patch.dict(os.environ, {"RA_KEEP_ALIVE": "10m"}, clear=True))
        self.db = base / "test.db"
        # 모델 서버와 실제 모델 폴더를 보지 않게 한다.
        os.environ["OLLAMA_MODELS"] = str(base / "store")
        self.sizes = self.enterContext(patch("ra_free.environment.remote_files", return_value={"sha256:a": 700}))
        self.ollama = FakeOllama()
        self.addCleanup(self.ollama.stop)
        port = self.ollama.server_port
        self.enterContext(patch("ra_free.model_registry.HTTPConnection",
                                lambda host, _, timeout: HTTPConnection(host, port, timeout=timeout)))
        self.enterContext(patch.object(StreamSocket, "connect", lambda sock, address:
                                       socket.socket.connect(sock, ("127.0.0.1", port))))
        self.enterContext(patch("desktop_bridge.ensure_ollama"))
        self.enterContext(patch("desktop_bridge.preload", return_value=dict(model="demo")))

    # 말풍선이 보내는 준비 요청을 실행한다.
    def guide(self):
        events = []
        bridge.prepare_model(events.append, Cancellation(), self.db, True)
        return events

    # 하나뿐인 모델은 저장하고 이어서 준비한다. 다음 실행에서는 안내하지 않는다.
    def test_single_model_is_selected(self):
        self.ollama.models = [model("only:1b")]
        first, second = self.guide(), self.guide()
        self.assertEqual((first[0]["setup"]["state"], first[0]["setup"]["model"]), ("selected", "only:1b"))
        self.assertEqual(first[-1]["type"], "PRELOAD_READY")
        self.assertEqual([e["type"] for e in second], ["MODEL_LOADING", "PRELOAD_READY"])
        self.assertEqual(local_model(self.db), ("only:1b", "saved"))

    # 여러 개면 고르게 하고, 없으면 추천 모델을 제안한다.
    def test_user_decides(self):
        for rows, state in (([model("a:1b"), model("b:1b")], "choose"), ([], "download")):
            self.ollama.models = rows
            events = self.guide()
            self.assertEqual([e["type"] for e in events], ["SETUP", "PRELOAD_SKIPPED"])
            self.assertEqual(events[0]["setup"]["state"], state)
            self.assertEqual(len(events[0]["setup"]["choices"]), len(rows))
            self.assertEqual(events[0]["setup"]["offers"][0]["name"], NAME)
            # PC 점검과 인터넷 확인은 새로 받아야 할 때만 한다.
            self.assertEqual("plan" in events[0]["setup"], state == "download")
            self.assertEqual(self.sizes.called, state == "download")
        self.assertEqual(events[0]["setup"]["plan"]["size"], 700)
        json.dumps(events)
        self.assertEqual(local_model(self.db)[0], "")

    # 다른 모델이 함께 있어도 검증한 기본 모델이 있으면 묻지 않고 사용한다.
    def test_default_model_is_ready(self):
        self.ollama.models = [model("a:1b"), model(NAME)]
        events = self.guide()
        self.assertEqual((events[0]["setup"]["state"], events[-1]["type"]), ("selected", "PRELOAD_READY"))
        self.assertEqual(local_model(self.db), (NAME, "saved"))

    # .env나 저장된 이름이 설치되지 않았으면 다른 모델로 몰래 바꾸지 않는다.
    def test_missing_choice_is_not_replaced(self):
        os.environ["OLLAMA_MODEL"] = "gone:1b"
        self.ollama.models = [model("only:1b")]
        self.assertEqual(self.guide()[0]["setup"]["state"], "choose")
        self.assertEqual(local_model(self.db)[0], "gone:1b")

    # Ollama 설치 여부에 따라 설치 안내와 실행 안내를 구분한다.
    def test_offline(self):
        for found, state in ((None, "missing"), (["ollama.exe"], "stopped")):
            with patch("desktop_bridge.ensure_ollama", side_effect=ProviderError("OLLAMA_START", "x")), \
                    patch.object(model_setup, "command", return_value=found):
                self.assertEqual(self.guide()[0]["setup"]["state"], state)

    # 기존 창의 준비 요청은 안내 이벤트 없이 이전과 같이 동작한다.
    def test_old_window(self):
        events = []
        bridge.prepare_model(events.append, Cancellation(), self.db)
        self.assertEqual([e["type"] for e in events], ["MODEL_LOADING", "PRELOAD_READY"])

    # 내려받기 응답을 정하고 브리지로 요청한다.
    def pull(self, rows, name=NAME, token=None, stop=None):
        self.ollama.pulls = rows
        events = []

        def emit(item):
            events.append(item)
            if stop and item["type"] == "PULL_PROGRESS":
                stop()
        bridge.pull_model(dict(model=name), emit, token or Cancellation(), self.db)
        return events

    # 진행률은 줄지 않고 완료되면 그 모델을 사용한다. 이미 쓰는 모델은 바꾸지 않는다.
    def test_pull(self):
        size = model_setup.CATALOG[0]["size"]
        rows = [dict(status="pulling manifest"), dict(status="pulling a", digest="a", total=size - 10, completed=size // 2),
                dict(status="pulling a", digest="a", total=size - 10, completed=size - 10),
                dict(status="pulling b", digest="b", total=10), dict(status="verifying sha256 digest"), dict(status="success")]
        self.ollama.models = [model(NAME)]
        events = self.pull(rows)
        done = [e["done"] for e in events if e["type"] == "PULL_PROGRESS"]
        self.assertEqual(done, sorted(done))
        self.assertEqual(events[-1], dict(type="COMPLETED", model=NAME))
        self.assertEqual(local_model(self.db), (NAME, "saved"))
        self.assertEqual(self.ollama.bodies[-1], dict(model=NAME, stream=True))
        self.ollama.models.append(model("mine:1b"))
        bridge.registry.select(self.db, "mine:1b")
        self.assertEqual(self.pull(rows)[-1]["model"], "mine:1b")

    # 오류와 끊김은 원문 없이 실패로 끝나고 선택을 저장하지 않는다.
    def test_pull_failure(self):
        for rows in ([dict(error="private path")], [dict(status="pulling manifest")], ["broken"]):
            with self.assertRaises(ProviderError) as caught:
                self.pull(rows)
            self.assertEqual(caught.exception.code, "MODEL_PULL")
            self.assertNotIn("private", str(caught.exception))
        with self.assertRaises(ValueError):
            self.pull([], "other:1b")
        self.assertEqual(local_model(self.db)[0], "")

    # 공간이 부족하면 요청하지 않고, 받아 둔 조각이 있으면 남은 만큼만 요구한다.
    def test_disk_space(self):
        folder = self.db.parent / "models"
        (folder / "blobs").mkdir(parents=True)
        os.environ["OLLAMA_MODELS"] = str(folder)
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=500)):
            with self.assertRaisesRegex(ValueError, "디스크 공간"):
                self.pull([])
            self.assertEqual(self.ollama.bodies, [])
            (folder / "blobs" / "sha256-a-partial").write_bytes(b"x" * 1000)
            (folder / "blobs" / "sha256-a-partial-0").write_text('{"N":0,"Offset":0,"Size":1000,"Completed":600}', "utf8")
            self.sizes.return_value = {"sha256:a": 1000}
            model_setup.check_space(NAME, 1000)
            self.sizes.return_value = {"sha256:a": 1200}
            with self.assertRaises(ValueError):
                model_setup.check_space(NAME, 1200)

    def test_embedding_pull_preserves_chat(self):
        search = model_setup.VECTOR_MODEL
        self.ollama.models = [model(NAME)]
        bridge.registry.select(self.db, NAME)
        def offers():
            return [m["name"] for m in bridge.handle(dict(action="health"), self.db)["setup"]["offers"]]
        self.assertIn(search, offers())
        self.ollama.models.append(dict(model(search), capabilities=["embedding"]))
        self.pull([dict(status="success")], name=search)
        self.assertEqual(local_model(self.db)[0], NAME)
        self.assertNotIn(search, offers())

    def test_download_size_consistency(self):
        env = model_setup.environment
        blobs = env.model_folder() / "blobs"
        blobs.mkdir(parents=True)
        (blobs / "sha256-other-partial-0").write_text('{"Completed":600}', "utf8")
        with patch.object(env, "free_space", return_value=500), patch.object(env, "machine", return_value=[]):
            self.sizes.return_value = {"sha256:a": 1000}
            self.assertEqual(env.plan(NAME, 1000)["size"], 1000)
            with self.assertRaises(ValueError):
                model_setup.check_space(NAME, 1000)
            (blobs / "sha256-b").write_bytes(bytes(600))
            self.sizes.return_value = {"sha256:a": 400, "sha256:b": 600}
            self.assertEqual(env.plan(NAME, 1000)["size"], 400)
            model_setup.check_space(NAME, 1000)
            self.sizes.side_effect = OSError()
            self.assertEqual(env.plan(NAME, 1000)["size"], 1000)
            with self.assertRaises(ValueError):
                model_setup.check_space(NAME, 1000)

    # 응답을 기다리는 중에도 바로 중지하고 연결을 닫는다.
    def test_cancel(self):
        token = Cancellation()
        with self.assertRaises(Cancelled):
            self.pull([dict(status="a", digest="a", total=100, completed=10), "wait"], token=token, stop=token.cancel)
        self.assertEqual(local_model(self.db)[0], "")

    # 설정 창의 진단에도 같은 안내가 들어간다.
    def test_health(self):
        self.ollama.models = [model("a:1b"), model("b:1b")]
        result = bridge.handle(dict(action="health"), self.db)
        self.assertEqual((result["setup"]["state"], result["names"]), ("choose", ["a:1b", "b:1b"]))
        bridge.handle(dict(action="models", model="b:1b"), self.db)
        self.assertEqual(bridge.handle(dict(action="health"), self.db)["setup"]["state"], "ready")
        json.dumps(result)


if __name__ == "__main__":
    unittest.main()
