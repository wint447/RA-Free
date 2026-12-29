from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ra_free.database.repositories import embeddings as cache
from ra_free.rag import embeddings as emb, index


class EmbeddingTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", base / "logs"))
        self.root = base / "app"
        self.root.mkdir()
        self.file = self.root / "main.py"
        self.file.write_text("hello", encoding="utf8")
        self.db = base / "test.db"
        self.key = index.register(self.db, str(self.root))
        index.refresh(self.db, self.key)
        self.digest = self.enterContext(patch.object(emb, "model_digest", return_value="a"))
        self.embed = self.enterContext(patch.object(emb, "embed", return_value=[[0.5, -0.5]]))

    def run_build(self):
        return emb.build(self.db, self.key, None, "demo", 2)

    def cached(self):
        return list(cache.inputs(self.db, self.key, ("demo", "a", 2), cached=True))

    def test_reuse_and_version(self):
        self.assertEqual(self.run_build(), 1)
        self.assertEqual(self.cached()[0][1], (0.5, -0.5))
        self.assertEqual(self.run_build(), 0)
        self.embed.assert_called_once()
        self.digest.return_value = "b"
        self.assertEqual(self.run_build(), 1)
        self.assertFalse(self.cached())

    def test_cascade_and_change(self):
        self.run_build()
        self.file.write_text("world", encoding="utf8")
        index.refresh(self.db, self.key)
        self.assertFalse(self.cached())
        self.assertEqual(self.run_build(), 1)
        index.clear(self.db, self.key)
        self.assertFalse(self.cached())
        from ra_free.database import db_engine
        with db_engine(self.db).connect() as db:
            self.assertEqual(db.exec_driver_sql("SELECT count(*) FROM chunk_embeddings").scalar(), 0)

    def test_invalid_vectors(self):
        for value in ([1], [0, 0], [1, float("nan")]):
            self.embed.return_value = [value]
            with self.assertRaises(ValueError):
                self.run_build()
        self.assertFalse(self.cached())

    def test_concurrent_change(self):
        self.digest.side_effect = ["a", "b"]
        with self.assertRaises(RuntimeError):
            self.run_build()
        self.assertFalse(self.cached())
        pending = list(cache.inputs(self.db, self.key, ("demo", "a", 2)))
        self.file.write_text("other", encoding="utf8")
        index.refresh(self.db, self.key)
        with self.assertRaises(RuntimeError):
            cache.save_batch(self.db, self.key, ("demo", "a", 2), pending, [bytes(8)])

    def test_resume(self):
        for i in range(8):
            (self.root / f"{i}.py").write_text("hello", encoding="utf8")
        index.refresh(self.db, self.key)
        self.embed.side_effect = [[[1, 0]] * 8, TimeoutError(), [[0, 1]]]
        with self.assertRaises(TimeoutError):
            self.run_build()
        self.assertEqual(len(self.cached()), 8)
        self.assertEqual(self.run_build(), 1)
        self.assertEqual(len(self.cached()), 9)
