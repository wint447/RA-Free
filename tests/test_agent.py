"""Agent 상태 전이와 권한, 실제 임시 파일 변경과 중복 방지를 검증한다."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ra_free.agent.manager import Manager
from ra_free.core.cancellation import Cancellation, Cancelled
from ra_free.database import db_engine
from ra_free.database.models import AgentStep
from ra_free.database.repositories import tasks
from ra_free.rag import index
from ra_free.tools import commands


class AgentTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.db = path/"test.db"
        self.root = path/"app"
        (self.root/"tests").mkdir(parents=True)
        self.file = self.root/"sample.txt"
        self.file.write_bytes(b"first\r\ncount = 731\r\nlast\r\n")
        self.key = index.register(self.db,str(self.root))
        self.engine = db_engine(self.db)
        self.enterContext(patch.dict(os.environ, {"OLLAMA_MODEL":"demo"}))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR",path/"logs"))
        self.enterContext(patch("ra_free.model_registry.installed",return_value=[dict(name="demo:latest",capabilities=["tools"])]))
        self.enterContext(patch("ra_free.engine.stream",self.model))
        self.actions, self.offers, self.events = [], [], []
        self.change = 731
        self.manager = Manager(self.db,self.key,self.events.append,self.approve,Cancellation())
        self.req = dict(goal="sample.txt 2줄만 변경 /run test")

    def model(self, name, context, cancel, messages, tools):
        names = {t["function"]["name"] for t in tools}
        self.offers.append(names)
        if "preview_edit" in names and messages[-1]["role"]!="tool":
            self.change += 1
            args = dict(path="sample.txt",start_line=2,end_line=2,replacement=f"count = {self.change}")
            yield "TOOL_CALLS",dict(calls=[dict(function=dict(name="preview_edit",arguments=args))])
        yield "DELTA",dict(content="sample.txt 2줄을 고칩니다.")
        yield "USAGE",dict(input_tokens=50,output_tokens=10,finish_reason="stop")

    def approve(self, kind, msg, **details):
        self.actions.append(kind)
        return True

    def create(self):
        return tasks.create(self.engine,self.key,"demo","작업","demo")

    # 다른 파일과 같은 문자열이 있어도 선택한 파일만 승인 범위로 사용한다.
    def test_pet_find_selection(self):
        other=self.root/"other.py"
        other.write_text("count = 0")
        def confirm(kind,msg,**details):
            self.actions.append(kind)
            if kind=="TARGET":
                rows=details["candidates"]
                self.assertEqual({r["path"] for r in rows},{"sample.txt","other.py"})
                return next(i for i,r in enumerate(rows) if r["path"]=="sample.txt")
            return True
        self.manager.confirm=confirm
        self.assertEqual(self.manager.run(dict(goal="pet-find count 값을 찾아서 732로 변경해줘")),"DONE",self.events)
        self.assertNotIn("preview_edit",self.offers[0])
        self.assertEqual(self.actions,["TARGET","EDIT"])
        self.assertIn(b"732",self.file.read_bytes())
        self.assertEqual(other.read_text(),"count = 0")
        self.assertEqual(self.manager.run(dict(goal=f"undo {self.manager.task.id}")),"DONE")

    def test_pet_find_repeated(self):
        from ra_free.agent.locator import candidates
        self.manager.read_evidence=[]
        (self.root/"login.py").write_text('def login():\n    print("로그인 실패")\n    print("로그인 실패")\n',encoding="utf8")
        _,rows=candidates(self.manager,"로그인 실패 문구가 두 번 나오는 문제를 고쳐줘","fake.py 5줄")
        self.assertEqual([(r["path"],r["start"],r["end"]) for _,r,_ in rows],[("login.py",2,3)])

        (self.root/"other.py").write_bytes((self.root/"login.py").read_bytes())
        _,rows=candidates(self.manager,"login.py에서 로그인 실패 중복을 고쳐줘","")
        self.assertEqual([r["path"] for _,r,_ in rows],["login.py"])
        from ra_free.tools.files import compare_lines
        lines=(self.root/"login.py").read_text(encoding="utf8").splitlines()
        new,_=compare_lines("login.py",lines,dict(start_line=2,end_line=3,replacement=lines[1].strip()))
        self.assertEqual(new,lines[1:2])

    def test_pet_find_missing(self):
        (self.root/".env").write_text("hidden_symbol")
        self.assertEqual(self.manager.run(dict(goal="pet-find hidden_symbol 수정해줘")),"FAILED")
        self.assertFalse(self.actions)

    def test_pet_find_stale(self):
        def change(kind,msg,**details):
            self.assertEqual(kind,"TARGET")
            self.file.write_bytes(b"changed")
            return 0
        self.manager.confirm=change
        self.assertEqual(self.manager.run(dict(goal="pet-find count 변경해줘")),"FAILED")
        self.assertEqual(self.file.read_bytes(),b"changed")
        self.assertEqual(len(self.offers),1)

    def test_pet_find_no_selection(self):
        for value in (True,False,-1,30,None):
            self.manager.confirm=lambda *a,**kw:value
            with self.assertRaises(Cancelled):
                self.manager.run(dict(goal="pet-find count 변경해줘"))
            self.assertIn(b"731",self.file.read_bytes())

    def test_pet_edit_restore_only(self):
        original = self.file.read_bytes()
        with patch.object(commands,"execute") as command:
            self.assertEqual(self.manager.run(dict(goal='pet-edit "sample.txt" 2 2 값을 변경해줘')),"DONE")
            self.assertEqual(self.actions,["PLAN","EDIT"])
            self.assertEqual(self.file.read_bytes(),original.replace(b"731",b"732"))
            self.assertIn("테스트 미실행",self.manager.task.plan_json["result"])
            self.assertEqual(self.manager.run(dict(goal=f"undo {self.manager.task.id}")),"DONE")
            self.assertEqual(self.file.read_bytes(),original)
            command.assert_not_called()

    def test_pet_edit_scope(self):
        original = self.file.read_bytes()
        for goal in ['"sample.txt" 1 1 수정','"sample.txt" 2 9 변경','"../sample.txt" 2 2 변경',
                     '"sample.txt" 2 2 수정 /run test','"sample.txt" 2 2 수정 b.txt 3줄 변경']:
            with self.subTest(goal=goal):
                self.assertEqual(self.manager.run(dict(goal="pet-edit "+goal)),"FAILED")
                self.assertEqual(self.file.read_bytes(),original)
        self.assertNotIn("EDIT",self.actions)

    def test_pet_edit_approval_conflict(self):
        def changed(kind,msg,**details):
            if kind=="EDIT":
                self.file.write_bytes(b"someone else")
            return True
        self.manager.confirm=changed
        self.assertEqual(self.manager.run(dict(goal='pet-edit "sample.txt" 2 2 수정')),"FAILED")
        self.assertEqual(self.file.read_bytes(),b"someone else")

    def test_create_file(self):
        goal = 'create "src/new folder/a.txt" 한 줄 작성'
        self.assertEqual(self.manager.run(dict(goal=goal)), "DONE")
        self.assertEqual((self.root/"src/new folder/a.txt").read_text("utf8"), "sample.txt 2줄을 고칩니다.")
        self.assertEqual(self.actions, ["PLAN","EDIT"])
        self.assertFalse(any(self.offers))
        self.assertIn("색인 완료", self.manager.task.plan_json["result"])

    def test_create_empty_and_folder(self):
        self.assertEqual(self.manager.run(dict(goal="mkdir foo/bar")), "DONE")
        self.assertTrue((self.root/"foo/bar").is_dir())
        self.assertEqual(self.manager.run(dict(goal="create foo/bar/empty.py")), "DONE")
        self.assertEqual((self.root/"foo/bar/empty.py").read_bytes(), b"")
        self.assertFalse(self.offers)

    def test_create_exclusions(self):
        (self.root/".raignore").write_text("skip/\n")
        for name in ["sample.txt","../out.txt","C:/abc.txt","NUL.txt",".env","skip/a.py",
                     "a/../one.txt","data/a.txt","secrets.json","foo.exe","dir/file.txt:alt"]:
            with self.subTest(name=name):
                self.assertEqual(self.manager.run(dict(goal="create "+name)), "FAILED")
        self.assertFalse(self.actions)

    def test_create_cancel_and_conflict(self):
        dest = self.root/"late.txt"
        self.manager.confirm = lambda kind, *a, **kw: kind=="PLAN"
        with self.assertRaises(Cancelled):
            self.manager.run(dict(goal="create sub/file.py"))
        self.assertFalse((self.root/"sub").exists())

        def conflict(kind, *args, **kwargs):
            if kind=="EDIT":
                dest.write_bytes(b"other")
            return True

        self.manager.confirm = conflict
        self.assertEqual(self.manager.run(dict(goal="create late.txt")), "FAILED")
        self.assertEqual(dest.read_bytes(), b"other")

    def test_version_and_isolation(self):
        t = self.create()
        with self.assertRaises(ValueError):
            self.create()
        with self.assertRaises(ValueError):
            tasks.get(self.engine,self.key+1,t.id)
        op=str(uuid4())
        nxt=tasks.move(self.engine,t,"WAIT_PLAN",operation_id=op)
        with self.assertRaises(ValueError):
            tasks.move(self.engine,t,"WAIT_PLAN")
        with self.assertRaises(IntegrityError):
            tasks.move(self.engine,nxt,"PROPOSING",operation_id=op)
        self.assertEqual(tasks.get(self.engine,self.key,t.id).state,"WAIT_PLAN")
        with self.assertRaises(ValueError):
            tasks.move(self.engine,nxt,"DONE")

    def setup_batch(self):
        self.other = self.root/"other.txt"
        self.other.write_bytes(b"first\ncount = 731\nlast\n")
        self.req["goal"] = "sample.txt 2줄, other.txt 2줄 값을 1씩 증가"
        def model(name, context, cancel, messages, tools):
            for kind, data in self.model(name,context,cancel,messages,tools):
                if kind=="TOOL_CALLS":
                    data["calls"][0]["function"]["arguments"]["path"] = self.manager.range[0]
                yield kind,data
        self.enterContext(patch("ra_free.engine.stream",model))
        self.execute = self.enterContext(patch.object(commands,"execute",return_value=dict(
            state="passed",exit_code=0,content="ok")))

    def test_batch_and_undo(self):
        self.setup_batch()
        self.assertEqual(self.manager.run(self.req),"DONE",self.events)
        self.assertEqual(self.actions,["PLAN","EDIT","COMMAND"])
        self.assertIn(b"732",self.file.read_bytes())
        self.assertIn(b"733",self.other.read_bytes())
        key = self.manager.task.id
        self.assertEqual(self.manager.run(dict(goal=f"undo {key}")),"DONE",self.events)
        self.assertEqual(self.file.read_bytes(),b"first\r\ncount = 731\r\nlast\r\n")
        self.assertEqual(self.other.read_bytes(),b"first\ncount = 731\nlast\n")
        self.assertEqual(self.manager.run(dict(goal=f"undo {key}")),"FAILED")

    def test_batch_preflight(self):
        self.setup_batch()
        def conflict(kind,*args,**kwargs):
            if kind=="EDIT":
                self.other.write_bytes(b"outside")
            return True
        self.manager.confirm=conflict
        self.assertEqual(self.manager.run(self.req),"FAILED",self.events)
        self.assertIn(b"731",self.file.read_bytes())
        self.assertEqual(self.other.read_bytes(),b"outside")
        self.execute.assert_not_called()

    def test_batch_rollback(self):
        from ra_free.tools import edits
        self.setup_batch()
        apply = edits.edit_request
        def fail(db,project,req):
            if req["action"]=="apply_edit" and self.manager.task.plan_json.get("saved"):
                raise ValueError("두 번째 파일 잠금")
            return apply(db,project,req)
        with patch.object(edits,"edit_request",fail):
            self.assertEqual(self.manager.run(self.req),"FAILED",self.events)
        self.assertIn("자동 복원 완료",self.manager.task.plan_json["result"])
        for path in (self.file,self.other):
            self.assertIn(b"731",path.read_bytes())

    def test_retry_only_named_file(self):
        self.setup_batch()
        self.execute.side_effect=[dict(state="failed",exit_code=1,content="other.txt failed"),
                                  dict(state="passed",exit_code=0,content="ok")]
        self.assertEqual(self.manager.run(self.req),"DONE",self.events)
        self.assertEqual(len(self.manager.task.plan_json["saved"]),3)
        self.assertIn(b"732",self.file.read_bytes())
        self.assertIn(b"734",self.other.read_bytes())

    def test_undo_after_retry(self):
        self.setup_batch()
        self.execute.side_effect=[dict(state="failed",exit_code=1,content="failure"),
                                  dict(state="passed",exit_code=0,content="ok")]
        self.assertEqual(self.manager.run(self.req),"DONE",self.events)
        self.assertEqual(self.manager.run(dict(goal=f"undo {self.manager.task.id}")),"DONE",self.events)
        for path in (self.file,self.other):
            self.assertIn(b"731",path.read_bytes())

    def test_deps_and_stats(self):
        (self.root/"service.py").write_text("from lib import add\n")
        (self.root/"lib.py").write_text("add = 1\n")
        self.assertEqual(self.manager.run(dict(goal="deps service.py")),"DONE")
        self.assertIn("lib.py",self.events[-1]["message"])
        self.manager.run(dict(goal="mkdir stats"))
        self.manager.run(dict(goal="stats"))
        self.assertIn("100.0%",self.events[-1]["message"])

    def test_external_reject(self):
        self.manager.confirm=lambda *a,**kw: False
        with patch("ra_free.agent.advisor.external.preview",return_value={"max_cost":0.1}), \
                patch("ra_free.agent.advisor.chat") as chat, self.assertRaises(Cancelled):
            self.manager.run(dict(goal="gemini sample.txt 2줄 변경"))
        chat.assert_not_called()

    def test_undo_creation(self):
        for goal in ["create p/q/t.txt 내용 작성","mkdir p/q","create p/q/t.txt"]:
            self.assertEqual(self.manager.run(dict(goal=goal)),"DONE",self.events)
            self.assertEqual(self.manager.run(dict(goal=f"undo {self.manager.task.id}")),"DONE",self.events)
            self.assertFalse((self.root/"p").exists())

    def test_undo_creation_conflicts(self):
        self.manager.run(dict(goal="create p/q/a.txt"))
        goal = f"undo {self.manager.task.id}"
        target = self.root/"p/q/a.txt"
        target.write_bytes(b"changed")
        self.assertEqual(self.manager.run(dict(goal=goal)),"FAILED")
        target.write_bytes(b"")
        sibling = target.with_name("other.py")
        sibling.write_bytes(b"new")
        self.assertEqual(self.manager.run(dict(goal=goal)),"FAILED")
        self.assertTrue(target.exists())
        self.assertTrue(sibling.exists())

    def test_gemini_advice(self):
        import json
        with patch.dict(os.environ,dict(GEMINI_MODEL="gemini-3.8-flash",GEMINI_API_KEY="test-key")), \
                patch("ra_free.providers.HTTPSConnection") as connection, \
                patch.object(commands,"execute",return_value=dict(state="passed",exit_code=0,content="ok")):
            reply = connection.return_value.getresponse.return_value
            reply.status=200
            reply.read.return_value=json.dumps(dict(candidates=[dict(content=dict(parts=[dict(text="한 줄 수정")]),
                finishReason="STOP")],usageMetadata=dict(promptTokenCount=10,candidatesTokenCount=5))).encode()
            self.assertEqual(self.manager.run(dict(goal="gemini sample.txt 2줄 변경")),"DONE",self.events)
            self.assertEqual(self.actions,["EXTERNAL","PLAN","EDIT","COMMAND"])
            self.assertEqual(connection.return_value.request.call_count,1)
            self.assertEqual(self.manager.task.plan_json["advice"],"한 줄 수정")

    def test_dependency_order(self):
        from ra_free.agent.insights import order
        from types import SimpleNamespace
        scope = SimpleNamespace(path=self.db,project_id=self.key,check=lambda:None)
        for ext,code in [("ts","import {x} from './lib'"),("py","from lib import x")]:
            names = [f"service.{ext}",f"lib.{ext}"]
            for name,body in zip(names,[code,"x=1"]):
                (self.root/name).write_text(body)
            ordered,_ = order(scope,[{"path":n} for n in names])
            self.assertEqual(ordered[0]["path"],names[1])

    def test_git_status(self):
        import shutil
        import subprocess
        if not shutil.which("git"):
            self.skipTest("Git 미설치")
        subprocess.run(["git","init","-q"],cwd=self.root,check=True)
        tracked = self.root/"tracked.py"
        tracked.write_text("original\\n")
        subprocess.run(["git","add","tracked.py"],cwd=self.root,check=True)
        tracked.write_text("updated\\n")
        (self.root/".env").write_text("ignored")
        self.assertEqual(self.manager.run(dict(goal="git")),"DONE")
        self.assertIn("?? sample.txt",self.events[-1]["message"])
        self.assertIn("작업 +1 -1",self.events[-1]["message"])
        self.assertIn("스테이징 +1 -0",self.events[-1]["message"])
        self.assertNotIn(".env",self.events[-1]["message"])

    def test_read_only(self):
        self.assertEqual(self.manager.run(dict(self.req,mode="plan")),"DONE")
        self.assertFalse(self.actions)
        self.assertNotIn("preview_edit",self.offers[0])
        self.assertIn(b"731",self.file.read_bytes())

    def test_cancel_before_save(self):
        self.manager.confirm=lambda kind,*a,**kw: kind=="PLAN"
        with self.assertRaises(Cancelled):
            self.manager.run(self.req)
        self.assertEqual(self.manager.task.state,"CANCELLED")
        self.assertIn(b"731",self.file.read_bytes())

    def test_verify_retry(self):
        results=[dict(state="failed",exit_code=1,content="failure"),dict(state="passed",exit_code=0,content="ok")]
        with patch.object(commands,"execute",side_effect=results):
            self.assertEqual(self.manager.run(self.req),"DONE")
        self.assertEqual(self.actions,["PLAN","EDIT","COMMAND","EDIT","COMMAND"])
        self.assertEqual(self.file.read_bytes(),b"first\r\ncount = 733\r\nlast\r\n")
        with Session(self.engine) as db:
            steps=list(db.scalars(select(AgentStep).order_by(AgentStep.sequence)))
            self.assertEqual([s.verification_state for s in steps if s.verification_state],["failed","passed"])

    def test_zero_tests(self):
        self.assertEqual(self.manager.run(self.req),"PARTIAL")
        self.assertIn("no_tests",self.manager.task.plan_json["result"])

    def test_interrupted_command(self):
        t=self.create()
        for state in ["WAIT_PLAN","PROPOSING","WAIT_EDIT","APPLYING","WAIT_COMMAND","VERIFYING"]:
            t=tasks.move(self.engine,t,state)
        with patch("ra_free.database.repositories.tasks.alive",return_value=False),patch.object(commands,"execute") as run:
            self.assertEqual(self.manager.run(dict(resume=t.id)),"PARTIAL")
            run.assert_not_called()

    def test_no_command_when_rejected(self):
        self.manager.confirm=lambda kind,*a,**kw: kind!="COMMAND"
        with patch.object(commands,"execute") as run:
            with self.assertRaises(Cancelled):
                self.manager.run(self.req)
            run.assert_not_called()
        self.assertEqual(self.manager.task.state,"PARTIAL")
        self.assertIn(b"732",self.file.read_bytes())

    def test_stop_on_second_failure(self):
        with patch.object(commands,"execute",return_value=dict(
                state="failed",exit_code=1,content="same failure")) as run:
            self.assertEqual(self.manager.run(self.req),"PARTIAL")
            self.assertEqual(run.call_count,2)

    def test_no_budget_reset(self):
        self.manager.task=self.create()
        self.manager.consume("edits")
        self.manager.consume("edits")
        with self.assertRaises(ValueError):
            self.manager.consume("edits")
        self.assertEqual(tasks.get(self.engine,self.key,self.manager.task.id).plan_json["edits"],2)
