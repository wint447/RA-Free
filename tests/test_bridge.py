import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Timer
import unittest
from unittest.mock import patch

from fake_ollama import TEXT, FakeOllama
from ra_free.database import db_engine, repository

ROOT = Path(__file__).resolve().parents[1]
# 자식 프로세스의 DB, 로그, 모델 연결을 테스트 전용 경로로 바꾼 뒤 브리지를 실행한다.
CHILD = """
import os, sys, socket
from pathlib import Path
import desktop_bridge as bridge
from ra_free import diagnostics
from ra_free.ollama_stream import StreamSocket
root, port = Path(sys.argv[1]), int(sys.argv[2])
diagnostics.LOG_DIR = root / "logs"
bridge.load_env = lambda: None
bridge.ensure_ollama = lambda cancel=None: None
bridge.preload = lambda db: {"model": "demo"}
bridge.registry.suggest = lambda db, prompt: None
StreamSocket.connect = lambda sock, address: socket.socket.connect(sock, ("127.0.0.1", port))
protocol, sys.stdout = sys.stdout.buffer, sys.stderr
bridge.serve_stream(0, protocol, root / "test.db")
"""


# 실제 자식 프로세스와 파이프로 창 통신 규격을 검증한다.
class BridgeTests(unittest.TestCase):
    # 임시 폴더와 모의 Ollama를 준비한다.
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", self.root / "logs"))
        self.model = FakeOllama()
        self.addCleanup(self.model.stop)

    # 첫 요청을 보내고 표준 입력을 열어 둔 자식 프로세스를 만든다.
    def spawn(self, request, **env):
        child = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", CHILD, str(self.root), str(self.model.server_port)],
            cwd=ROOT, env=dict(os.environ, OLLAMA_MODEL="demo", RA_KEEP_ALIVE="10m") | env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        timer = Timer(20, child.kill)
        timer.start()
        for clean in (child.stderr.close, child.stdout.close, child.wait, child.kill,
                      child.stdin.close, timer.cancel):
            self.addCleanup(clean)
        self.write(child, request)
        return child

    # 한 행의 UTF-8 JSON을 보낸다.
    def write(self, child, request):
        child.stdin.write(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        child.stdin.flush()

    # 표준 출력의 모든 행이 이벤트인지 확인하며 끝까지 읽는다.
    def rest(self, child):
        events = [json.loads(line) for line in child.stdout]
        self.assertEqual(child.wait(5), 0)
        self.assertEqual(child.stderr.read(), b"")
        return events

    # 승인 전에는 실행하지 않고 같은 연결에서 받은 승인만 한 번 사용한다.
    def test_project_command(self):
        from ra_free.rag.index import register
        project = self.root/"app"
        (project/"tests").mkdir(parents=True)
        marker = project/"called"
        script = project/"tests"/"test_demo.py"
        script.write_text("import unittest, os\nfrom pathlib import Path\n"
                          "class Demo(unittest.TestCase):\n"
                          " def test_run(self):\n"
                          "  Path('called').touch()\n"
                          "  print('api_key=private-example')\n"
                          "  self.assertNotIn('GEMINI_API_KEY', os.environ)\n", "utf8")
        key = register(self.root/"test.db", str(project))
        for approve in (False, True):
            child = self.spawn(dict(action="command", project_id=key, kind="test"), GEMINI_API_KEY="private-example")
            review = json.loads(child.stdout.readline())
            self.assertEqual(review["type"], "COMMAND_REVIEW")
            self.assertIn(str(project), review["message"])
            self.assertIn("unittest", review["message"])
            self.assertFalse(marker.exists())
            self.write(child, dict(action="approve_command", approval=review["approval"], approved=approve))
            result = self.rest(child)[-1]
            if not approve:
                self.assertEqual(result["type"], "CANCELLED")
                self.assertFalse(marker.exists())
            else:
                self.assertTrue(marker.exists())
                self.assertEqual((result["state"], result["exit_code"]), ("passed", 0))
                self.assertNotIn("private-example", result["content"])
        logs = "".join(p.read_text("utf8") for p in (self.root/"logs").glob("*.log"))
        self.assertNotIn("private-example", logs)
        self.assertNotIn(project.name + "/tests", logs)

    # 검증 승인 전후로 저장한 파일이 바뀌면 실행 또는 성공 판정을 차단한다.
    def test_pet_verify_target(self):
        from ra_free.rag.index import register
        from ra_free.agent.manager import Manager
        from ra_free.core.cancellation import Cancellation
        project=self.root/"app"
        (project/"tests").mkdir(parents=True)
        target=project/"saved.txt"
        marker=project/"called"
        script=project/"tests/test_pet.py"
        script.write_text("import unittest\nfrom pathlib import Path\nclass Demo(unittest.TestCase):\n"
                          " def test_file(self):\n  Path('called').touch()\n  Path('saved.txt').write_text('edited')\n","utf8")
        db=self.root/"test.db"
        key=register(db,str(project))
        with patch.dict(os.environ,{"OLLAMA_MODEL":"demo"}):
            manager=Manager(db,key,lambda item:None,lambda *a,**kw:True,Cancellation())
            self.assertEqual(manager.run(dict(goal='create "saved.txt"')),"DONE")
        req=dict(action="command",project_id=key,kind="test",task_id=manager.task.id)
        for changed in (True,False):
            target.write_bytes(b"")
            child=self.spawn(req)
            review=json.loads(child.stdout.readline())
            self.assertEqual(review["type"],"COMMAND_REVIEW")
            self.assertIn("saved.txt",review["message"])
            if changed:
                target.write_bytes(b"different")
            self.write(child,dict(action="approve_command",approved=True,approval=review["approval"]))
            result=self.rest(child)[-1]
            if changed:
                self.assertEqual(result["type"],"ERROR")
                self.assertFalse(marker.exists())
            else:
                self.assertTrue(marker.exists())
                self.assertEqual(result["state"],"changed")
        outcome=self.rest(self.spawn(req))[-1]
        self.assertEqual(outcome["type"],"ERROR")

    # 계획 전용 경로에는 저장·명령 승인이 없고 재접속 후 작업 목록에 남는다.
    def test_agent_plan_and_history(self):
        from ra_free.rag.index import register
        project = self.root/"app"
        project.mkdir()
        key = register(self.root/"test.db", str(project))
        child = self.spawn(dict(action="agent", project_id=key, mode="plan", goal="파일 확인"))
        events = self.rest(child)
        self.assertFalse(any(e["type"]=="AGENT_REVIEW" for e in events))
        self.assertEqual(events[-1].get("state"), "DONE", events[-1])
        history = self.rest(self.spawn(dict(action="agent",project_id=key,mode="tasks")))
        self.assertIn("파일 확인", history[1]["message"])

    # 말풍선의 작업 번호와 일회용 응답이 생성·취소·복원까지 이어지는지 검사한다.
    def test_pet_create_restore(self):
        from ra_free.rag.index import register
        project = self.root/"pet"
        project.mkdir()
        key = register(self.root/"test.db", str(project))
        target = project/"회의 자료"/"a.txt"

        def run(goal, accept):
            child = self.spawn(dict(action="agent", project_id=key, mode="agent", goal=goal, session="AIPet"))
            seen, ids = [], set()
            for line in child.stdout:
                event = json.loads(line)
                if event["type"]=="TASK":
                    ids.add(event["task_id"])
                if event["type"]=="AGENT_REVIEW":
                    if seen:
                        self.assertNotEqual(seen[0], event["approval"])
                        self.write(child,dict(action="approve_command",approval=seen[0],approved=True))
                    self.assertEqual(event["name"], "EDIT" if seen else "PLAN")
                    seen.append(event["approval"])
                    self.assertEqual(target.exists(),goal.startswith("undo"))
                    self.write(child,dict(action="approve_command",approval=seen[-1],approved=accept or len(seen)==1))
            self.assertEqual(child.wait(5),0)
            self.assertEqual(len(ids),1)
            self.assertEqual(len(seen),2)
            self.assertEqual(event["type"],"COMPLETED" if accept else "CANCELLED")
            if accept:
                self.assertEqual(event["state"],"DONE")
            return ids.pop()

        goal='create "회의 자료/a.txt"'
        run(goal,False)
        self.assertFalse(target.parent.exists())
        created=run(goal,True)
        self.assertEqual(target.read_bytes(),b"")
        run(f"undo {created}",True)
        self.assertFalse(target.parent.exists())

    # 스트리밍 요청을 시작한다.
    def ask(self, prompt):
        return self.spawn(dict(action="stream", session="개발", prompt=prompt))

    # 입력을 닫지 않아도 조각이 먼저 도착하고 한 쌍만 저장된다.
    def test_stream(self):
        child = self.ask("질문 hold")
        while (item := json.loads(child.stdout.readline()))["type"] != "DELTA":
            pass
        self.assertEqual(item["content"], TEXT[0])
        self.assertIsNone(child.poll())
        self.model.release.set()
        events = self.rest(child)
        self.assertEqual(events[-1]["type"], "COMPLETED")
        self.assertEqual(TEXT[0] + "".join(e.get("content", "") for e in events), TEXT)
        rows = repository.history(self.root / "test.db", "ollama", "demo", "개발")
        self.assertEqual([(r["prompt"], r["answer"]) for r in rows], [("질문 hold", TEXT)])

    # 다른 요청의 취소는 무시하고 첫 응답 전의 해당 요청만 중지한다.
    def test_cancel(self):
        child = self.ask("before")
        rid = json.loads(child.stdout.readline())["request_id"]
        self.assertTrue(self.model.waiting.wait(10))
        self.write(child, dict(action="cancel", request_id="other"))
        self.write(child, dict(action="cancel", request_id=rid))
        events = self.rest(child)
        self.assertEqual([e["type"] for e in events], ["CONTEXT_READY", "CANCELLED"])
        self.assertEqual(repository.sessions(self.root / "test.db", 10, 0), [])

    # START보다 먼저 보낸 중지 요청도 유실하지 않는다.
    def test_cancel_before_start(self):
        child = self.ask("before")
        self.write(child, dict(action="cancel"))
        events = self.rest(child)
        self.assertEqual(events[0]["type"], "START")
        self.assertEqual([e["type"] for e in events].count("CANCELLED"), 1)
        self.assertEqual(events[-1]["type"], "CANCELLED")

    # 창이 비정상 종료되어 입력이 닫히면 부분 답변을 남기고 스스로 종료한다.
    def test_parent_exit(self):
        child = self.ask("hold")
        while json.loads(child.stdout.readline())["type"] != "DELTA":
            pass
        child.stdin.close()
        self.assertEqual(self.rest(child)[-1]["type"], "CANCELLED")
        with db_engine(self.root / "test.db").connect() as conn:
            self.assertEqual(tuple(conn.exec_driver_sql(
                "SELECT status, partial FROM generation_runs").one()), ("CANCELLED", TEXT[0]))

    # 잘못된 입력과 모델 오류를 안내 문구와 추적 번호가 있는 이벤트로 끝낸다.
    def test_errors(self):
        children = [self.ask("missing"), self.ask(" "), self.spawn(dict(action="unknown")), self.spawn([])]
        codes = []
        for child in children:
            last = self.rest(child)[-1]
            self.assertEqual(last["type"], "ERROR")
            self.assertTrue(last["message"] and last["request_id"])
            codes.append(last["code"])
        self.assertEqual(codes, ["MODEL_NOT_FOUND"] + ["CONFIG_OR_INPUT"] * 3)

    # 유지 시간이 0이면 모델 로딩을 시작하지 않는다.
    def test_preload(self):
        ready = self.spawn(dict(action="preload"))
        skipped = self.spawn(dict(action="preload"), RA_KEEP_ALIVE="0")
        self.assertEqual([e["type"] for e in self.rest(ready)], ["MODEL_LOADING", "PRELOAD_READY"])
        self.assertEqual([e["type"] for e in self.rest(skipped)], ["PRELOAD_SKIPPED"])


if __name__ == "__main__":
    unittest.main()
