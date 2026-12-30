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
