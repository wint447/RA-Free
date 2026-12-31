"""첫 실행 점검이 PC 상태를 구분하고, 받을 용량과 부족한 공간을 바르게 계산하는지 검증한다."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ra_free import environment as env

GIB = 1024 ** 3
NAME = "qwen3:4b-instruct"


# 임시 모델 폴더에서 네트워크 없이 확인한다.
class EnvironmentTests(unittest.TestCase):
    # 실제 모델 폴더와 분리한다.
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "models"
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODELS": str(self.folder)}))
        os.environ.pop("RA_OLLAMA_MODE", None)

    # 드라이브에 남은 공간을 정한다.
    def space(self, free):
        return patch("shutil.disk_usage", return_value=SimpleNamespace(free=free))

    # 전체 메모리 부족과 일시적인 여유 부족을 구분한다.
    def test_memory(self):
        for total, free, state, word in ((16, 8, "ok", "사용 가능"), (16, 2, "warn", "다른 프로그램"), (4, 3, "warn", "8 GB 이상")):
            with patch.object(env, "memory", return_value=(total * GIB, free * GIB)):
                result = env.memory_row()
            self.assertEqual(result["state"], state)
            self.assertIn(word, result["detail"])

    # 가장 큰 그래픽카드를 표시하고 내장 그래픽만 있으면 느릴 수 있다고 안내한다.
    def test_graphics(self):
        with patch.object(env, "graphics", return_value={"내장": 128 * 1024 ** 2, "A": 4 * GIB, "B": 8 * GIB}):
            self.assertEqual(env.graphics_row(), env.row("그래픽카드", "ok", "B 8 GB"))
            os.environ.update(RA_OLLAMA_MODE="own", SystemRoot=str(self.folder))
            self.assertIn("드라이버", env.graphics_row()["detail"])
        with patch.object(env, "graphics", return_value={"내장": 128 * 1024 ** 2}):
            self.assertIn("느릴 수", env.graphics_row()["detail"])

    # ARM과 오래된 Windows는 막지 않고 주의로 알린다.
    def test_system(self):
        for arm, build, state in ((False, 26100, "ok"), (True, 26100, "warn"), (False, 17763, "warn")):
            with patch.object(env, "is_arm", return_value=arm), \
                    patch("sys.getwindowsversion", return_value=SimpleNamespace(build=build)):
                self.assertEqual(env.system_row()["state"], state)

    # 실제 Windows에서도 각 조회가 오류 없이 끝난다.
    def test_real_machine(self):
        rows = env.machine()
        self.assertEqual([item["name"] for item in rows], ["Windows", "메모리", "그래픽카드", "저장 공간"])
        self.assertFalse([item for item in rows if "확인하지 못했습니다" in item["detail"]])

    # 조회 하나가 실패하면 원문 없이 주의로 바꾸고 나머지를 계속한다.
    def test_failed_check(self):
        with patch.object(env, "graphics", side_effect=OSError("private")):
            rows = env.machine()
        self.assertEqual(rows[2]["state"], "warn")
        self.assertNotIn("private", json.dumps(rows))

    # 완성된 파일과 받은 조각을 빼고, 미리 잡아 둔 전체 크기는 받은 양으로 보지 않는다.
    def test_remaining(self):
        files = {"sha256:a": 1000, "sha256:b": 50}
        self.assertEqual(env.remaining(1050, files), 1050)
        blobs = self.folder / "blobs"
        blobs.mkdir(parents=True)
        (blobs / "sha256-b").write_bytes(b"x" * 50)
        (blobs / "sha256-a-partial").write_bytes(b"x" * 1000)
        self.assertEqual(env.remaining(1050, files), 1000)
        for number, done in enumerate((300, 100)):
            (blobs / f"sha256-a-partial-{number}").write_text(json.dumps(dict(Completed=done)), "utf8")
        (blobs / "sha256-a-partial-2").write_text("broken", "utf8")
        self.assertEqual((env.remaining(1050, files), env.remaining(1050)), (600, 1050))

    # 공간이 부족할 때만 시작을 막고, 인터넷이 없으면 안내만 한다.
    def test_plan(self):
        size = 3 * env.GB
        with patch.object(env, "remote_files", return_value={"sha256:a": size}):
            for free, state, blocked in ((50, "ok", False), (4, "warn", False), (2, "fail", True)):
                with self.space(free * env.GB):
                    result = env.plan(NAME, size)
                self.assertEqual((result["checks"][3]["state"], result["blocked"]), (state, blocked))
                self.assertEqual((result["size"], result["resume"]), (size, False))
        with patch.object(env, "remote_files", side_effect=OSError("private")), self.space(50 * env.GB):
            result = env.plan(NAME, size)
        self.assertEqual((result["checks"][-1]["state"], result["blocked"], result["size"]), ("warn", False, size))
        self.assertNotIn("private", json.dumps(result))

    # 쓸 수 없는 모델 폴더에는 받기를 시작하지 않는다.
    def test_no_permission(self):
        self.folder.mkdir()
        with patch.object(env, "TemporaryFile", side_effect=PermissionError), self.space(50 * env.GB):
            self.assertEqual(env.storage_row(env.GB)["state"], "fail")
            self.assertEqual(env.storage_row()["state"], "ok")


if __name__ == "__main__":
    unittest.main()
