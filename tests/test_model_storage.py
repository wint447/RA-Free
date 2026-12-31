"""사용자 모델을 열지 않고 전용 저장소의 복사·검증·삭제 범위를 확인한다."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ra_free import model_storage as storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / "data" / "models"
        self.dest = self.base / "고른 폴더"
        self.dest.mkdir()
        self.enterContext(patch.object(storage.paths, "PACKAGED", True))
        self.enterContext(patch.object(storage.paths, "DATA", self.root.parent))
        self.enterContext(patch.object(storage.paths, "ROOT", self.base / "program"))
        self.enterContext(patch.dict(os.environ, OLLAMA_MODELS=str(self.root), RA_OLLAMA_MODE="own"))
        self.model = "qwen3:4b-instruct"
        self.manifest = self.root / "manifests/registry.ollama.ai/library/qwen3/4b-instruct"
        self.manifest.parent.mkdir(parents=True)
        digest = sha256(b"good").hexdigest()
        self.blob = self.root / "blobs" / ("sha256-" + digest)
        self.blob.parent.mkdir()
        self.blob.write_bytes(b"good")
        self.manifest.write_text(json.dumps(dict(config=dict(digest="sha256:" + digest,size=4),layers=[])))

    def run_op(self, op):
        return storage.operate(dict(op=op, model=self.model, parent=str(self.dest)), None)

    def test_copy(self):
        (self.root / ".env").write_text("no")
        target = Path(self.run_op("copy")["content"])
        self.assertEqual((target / self.blob.relative_to(self.root)).read_bytes(), b"good")
        self.assertFalse((target / ".env").exists())
        self.assertTrue(self.blob.exists())
        self.assertEqual((target / ".aipet-store").read_text(), target.name)

    def test_damaged_copy_and_repair(self):
        self.blob.write_bytes(b"fake")
        with self.assertRaises(ValueError):
            self.run_op("copy")
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.blob.read_bytes(), b"fake")
        self.assertEqual(self.run_op("check")["content"], "복구 필요")
        self.assertEqual(next(self.blob.parent.glob("damaged-*")).read_bytes(), b"fake")
        self.blob.write_bytes(b"good")
        self.assertIn("일치", self.run_op("check")["content"])

    def test_missing(self):
        self.blob.unlink()
        with self.assertRaises(ValueError):
            self.run_op("copy")
        self.assertEqual(self.run_op("check")["content"], "복구 필요")

    def test_guard(self):
        with patch.dict(os.environ, RA_OLLAMA_MODE="shared"):
            for op in ("copy","delete","clean","check","verify"):
                with self.assertRaises(ValueError):
                    self.run_op(op)
            self.assertFalse((Path(self.run_op("new")["content"]) / "blobs").exists())
        with patch.object(storage,"local_model",return_value=(self.model,"saved")):
            with self.assertRaises(ValueError):
                self.run_op("delete")
        self.assertTrue(self.blob.exists())

    def test_delete_selected_after_confirmation(self):
        with patch.object(storage,"local_model",return_value=(self.model,"saved")), \
                patch.object(storage.httpx,"Client") as client, \
                patch.object(storage.model_registry,"installed",return_value=[]), \
                patch.object(storage.model_registry,"reset") as reset:
            storage.operate(dict(op="delete",model=self.model,selected=self.model),None)
            client.return_value.__enter__.return_value.request.assert_called_once_with(
                "DELETE","/api/delete",json={"model":self.model})
            reset.assert_called_once_with(None)

    def test_space_and_overlap(self):
        with patch.object(storage.shutil,"disk_usage") as usage:
            usage.return_value.free=1
            with self.assertRaises(ValueError):
                self.run_op("copy")
        with self.assertRaises(ValueError):
            storage.copy_store(self.root, self.root / "blobs")
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_cleanup(self):
        fragment = self.blob.with_name(self.blob.name + "-partial-0")
        fragment.write_bytes(b"1")
        other = self.blob.parent / "not-a-model-partial-0"
        other.write_bytes(b"2")
        self.run_op("clean")
        self.assertTrue(self.blob.exists() and other.exists() and not fragment.exists())
