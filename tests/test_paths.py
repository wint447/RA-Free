"""개발 환경과 배포판의 데이터 위치 및 첫 실행 DB 생성을 별도 프로세스로 검사한다."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
# 설정된 경로와 저장소 종류를 JSON으로 출력한다.
SHOW = """
import json
from ra_free import diagnostics, paths
from ra_free.database import DB, backend
from main import ENV
print(json.dumps([str(DB), str(diagnostics.LOG_DIR), str(ENV), backend() if paths.PACKAGED else ""]))
"""
# 첫 실행과 재실행 뒤의 등록 내용과 백업 위치를 출력한다.
FIRST = """
import json
from ra_free.database import DB, backup, initialize, db_engine
from ra_free.rag import index
from alembic.config import Config
from alembic.script import ScriptDirectory
from ra_free.paths import ROOT
initialize()
initialize()
with db_engine(DB).connect() as db:
    version = db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
head = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
print(json.dumps([version == head, len(index.projects(DB)), str(backup())]))
"""


# 저장 위치가 섞이면 업데이트할 때 대화를 잃으므로 실제 실행 환경과 같게 확인한다.
class PathsTest(unittest.TestCase):
    # 데이터 폴더를 지정해 새 Python에서 코드를 시작한다.
    def start(self, code, data=None, **env):
        env = {k: v for k, v in os.environ.items() if k != "RA_DATA_DIR"} | env
        if data is not None:
            env["RA_DATA_DIR"] = str(data)
        return subprocess.Popen([sys.executable, "-X", "utf8", "-B", "-c", code], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # 정상 종료를 확인하고 출력한 JSON을 읽는다.
    def read(self, job):
        out, err = job.communicate(timeout=60)
        self.assertEqual(job.returncode, 0, err.decode("utf8", "replace")[-800:])
        return json.loads(out)

    def test_development_keeps_project_folder(self):
        self.assertEqual(self.read(self.start(SHOW)),
                         [str(ROOT / "data" / "ra_free.db"), str(ROOT / "logs"), str(ROOT / ".env"), ""])

    def test_packaged_uses_data_folder_and_sqlite(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "사용자 데이터"
            rows = self.read(self.start(SHOW, data, DB_BACKEND="postgresql"))
            self.assertEqual(rows, [str(data / "ra_free.db"), str(data / "logs"), str(data / ".env"), "sqlite"])

    def test_relative_folder_is_rejected(self):
        job = self.start(SHOW, "data")
        job.communicate(timeout=60)
        self.assertNotEqual(job.returncode, 0)

    # 말풍선은 이력 조회와 모델 준비를 함께 시작하므로 동시에 첫 실행이 일어난다.
    def test_first_run_together(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            data = Path(folder) / "새 폴더"
            jobs = [self.start(FIRST, data) for _ in range(3)]
            for latest, projects, saved in map(self.read, jobs):
                self.assertEqual((latest, projects), (True, 0))
                self.assertEqual(Path(saved).parent, data / "backups")


if __name__ == "__main__":
    unittest.main()
