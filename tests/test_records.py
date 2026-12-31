"""기억·대화·프로젝트 조회와 삭제가 고른 항목에만 적용되는지 임시 DB로 검증한다."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import desktop_bridge as bridge
from ra_free import records
from ra_free.database import db_engine, repository
from ra_free.database.models import (AgentStep, AgentTask, AnswerSource, Base, Conversation, GenerationRun, Memory,
                                     Message, Project, SystemPrompt, ToolCall)
from ra_free.database.repositories import tasks
from ra_free.rag import index

LOCAL = "ollama", "demo"


# 프로젝트 두 개와 일반 대화를 만들어 서로 영향을 주는지 확인한다.
class RecordTests(unittest.TestCase):
    # 색인한 폴더와 대화를 준비한다.
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch("ra_free.diagnostics.LOG_DIR", self.base / "logs"))
        self.db = self.base / "test.db"
        self.keys = []
        for name in ("one", "two"):
            (self.base / name).mkdir()
            (self.base / name / "note.txt").write_text(f"{name} hello", encoding="utf8")
            key = index.register(self.db, str(self.base / name))
            index.refresh(self.db, key)
            self.keys.append(key)

    # 질문 한 건과 요청 기록을 저장한다.
    def talk(self, title, prompt, project=None, provider=LOCAL, rid=None):
        repository.save(self.db, (*provider, title), prompt, "답변", 1, project_id=project)
        with Session(db_engine(self.db)) as db, db.begin():
            reply = db.scalar(select(func.max(Message.id)).where(Message.role == "assistant"))
            db.add(GenerationRun(request_id=rid or prompt, owner_pid=os.getpid(), provider=provider[0], model=provider[1],
                                 session=title, project_id=project, mode="stream", status="COMPLETED",
                                 message_id=reply, partial=None, reserved_cost=0.5))
            if project:
                db.add(AnswerSource(message_id=reply, position=1, path="note.txt", start_line=1, end_line=1,
                                    method="file", sha256=None))

    # 화면이 보내는 요청 하나를 처리한다.
    def ask(self, **req):
        return bridge.handle(dict(action="records", **req), self.db)

    # 테이블의 행 수를 센다.
    def count(self, table, *where):
        with Session(db_engine(self.db)) as db:
            return db.scalar(select(func.count()).select_from(table).where(*where))

    # 제목으로 대화 번호를 찾는다.
    def chat(self, title):
        return next(row["id"] for row in self.ask()["chats"] if row["title"] == title)

    # 외래키가 모두 유효한지 확인한다.
    def tearDown(self):
        with db_engine(self.db).connect() as db:
            self.assertEqual(db.exec_driver_sql("PRAGMA foreign_key_check").all(), [])

    def test_memory_add_and_erase(self):
        self.ask(op="add", content="  짧게 답해줘 ")
        rows = self.ask(op="add", content="탭 대신 공백", project_id=self.keys[0])["memories"]
        self.assertEqual([(r["content"], r["owner"]) for r in rows], [("탭 대신 공백", "one"), ("짧게 답해줘", "모든 대화")])
        left = self.ask(op="erase", kind="memory", id=rows[1]["id"])["memories"]
        self.assertEqual([r["content"] for r in left], ["탭 대신 공백"])
        for bad in (dict(op="add", content=" "), dict(op="add", content="가" * 501), dict(op="add", content="a", project_id=99),
                    dict(op="erase", kind="memory", id=rows[1]["id"]), dict(op="erase", kind="user", id=1),
                    dict(op="erase", kind="chat", id=True), dict(op="drop")):
            with self.assertRaises(ValueError):
                self.ask(**bad)

    def test_chat_erase_keeps_others(self):
        self.talk("방", "secret-question 첫 질문")
        self.talk("방", "프로젝트 질문", self.keys[0])
        self.talk("다른 방", "남는 질문")
        row = next(r for r in self.ask()["chats"] if r["title"] == "방" and not r["project_id"])
        self.assertEqual((row["preview"], row["turns"]), ("secret-question 첫 질문", 1))
        with Session(db_engine(self.db)) as db, db.begin():
            db.add_all([SystemPrompt(scope="session", session_id=row["id"], content="지침"),
                        Memory(session_id=row["id"], content="방 기억")])
        self.assertIn(b"secret-question", self.db.read_bytes())
        self.ask(op="erase", kind="chat", id=row["id"])
        self.assertNotIn(b"secret-question", self.db.read_bytes())
        self.assertEqual(sorted((r["title"], r["project"]) for r in self.ask()["chats"]), [("다른 방", ""), ("방", "one")])
        self.assertEqual((self.count(Message), self.count(GenerationRun), self.count(AnswerSource)), (4, 2, 1))
        self.assertEqual(repository.history(self.db, *LOCAL, "방"), [])
        self.assertEqual((self.count(SystemPrompt), self.count(Memory)), (0, 0))

    def test_external_cost_survives(self):
        self.talk("외부", "비밀 질문", provider=("gemini", "g"), rid="paid")
        self.ask(op="erase", kind="chat", id=self.chat("외부"))
        with Session(db_engine(self.db)) as db:
            run = db.get(GenerationRun, "paid")
            self.assertEqual((run.reserved_cost, run.message_id, run.session), (0.5, None, "(삭제된 대화)"))

    def test_saved_edit_stays_restorable_after_chat_erase(self):
        self.talk("방", "수정", self.keys[0], rid="edit")
        with Session(db_engine(self.db)) as db, db.begin():
            root = db.get(Project, self.keys[0]).root_path
            saved = dict(project_id=self.keys[0], root=root, path="note.txt", applied_hash="x")
            for number, name in enumerate(("preview_edit", "read_file"), 1):
                db.add(ToolCall(request_id="edit", sequence=number, name=name, status="COMPLETED", arguments=json.dumps(saved)))
        self.ask(op="erase", kind="chat", id=self.chat("방"))
        self.assertEqual(self.count(ToolCall), 1)
        listed = bridge.handle(dict(action="recent_edits", project_id=self.keys[0]), self.db)["message"]
        self.assertIn("note.txt", listed)
        self.ask(op="erase", kind="project", id=self.keys[0])
        self.assertEqual((self.count(ToolCall), self.count(GenerationRun)), (0, 0))

    def test_project_erase(self):
        one, two = self.keys
        self.talk("방", "하나", one)
        self.talk("방", "외부", one, ("gemini", "g"), "paid")
        self.talk("방", "둘", two)
        for key in self.keys:
            self.ask(op="add", content="기억", project_id=key)
        engine = db_engine(self.db)
        task = tasks.create(engine, one, "방", "목표", "demo")
        with self.assertRaisesRegex(ValueError, "진행 중"):
            self.ask(op="erase", kind="project", id=one)
        tasks.move(engine, task, "CANCELLED")
        self.assertEqual(self.count(AgentStep), 1)
        reply = self.ask(op="erase", kind="project", id=one)
        self.assertNotIn(one, [row["id"] for row in reply["projects"]])
        self.assertEqual([row["project"] for row in reply["chats"]], ["two"])
        self.assertEqual([row["owner"] for row in reply["memories"]], ["two"])
        self.assertEqual((self.count(AgentTask), self.count(AgentStep)), (0, 0))
        self.assertEqual(self.count(GenerationRun, GenerationRun.request_id == "paid", GenerationRun.project_id.is_(None)), 1)
        self.assertTrue((self.base / "one/note.txt").is_file())
        with engine.connect() as db:
            self.assertEqual(db.exec_driver_sql("SELECT count(*) FROM chunk_search").scalar(), 1)
        # 같은 폴더를 다시 추가하면 이전 대화 없이 새로 시작한다.
        again = index.register(self.db, str(self.base / "one"))
        self.assertEqual(index.refresh(self.db, again)["files"], 1)
        self.assertEqual(repository.history(self.db, *LOCAL, "방", project_id=again), [])

    def test_running_answer_blocks_erase(self):
        self.talk("방", "질문")
        with Session(db_engine(self.db)) as db, db.begin():
            db.add(GenerationRun(request_id="live", owner_pid=os.getpid(), provider="ollama", model="demo", session="방",
                                 mode="stream", status="GENERATING"))
        with self.assertRaisesRegex(ValueError, "진행 중"):
            self.ask(op="erase", kind="chat", id=self.chat("방"))
        self.assertEqual(self.count(Message), 2)

    def test_failure_rolls_back(self):
        self.talk("방", "질문", self.keys[0])
        with patch("ra_free.records.wipe", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.ask(op="erase", kind="project", id=self.keys[0])
        self.assertEqual((self.count(Message), self.count(Conversation), self.count(GenerationRun)), (2, 1, 1))

    # 새 테이블이 추가되면 삭제 범위도 검토하도록 알린다.
    def test_every_linked_table_is_known(self):
        linked = {name for name, table in Base.metadata.tables.items()
                  if {k.column.table.name for k in table.foreign_keys} & {"sessions", "projects", "messages"}}
        self.assertEqual(linked, {"sessions", "messages", "memories", "usage_logs", "system_prompts",
                                  "conversation_summaries", "context_logs", "project_files", "generation_runs",
                                  "answer_sources", "document_skips", "agent_tasks"})


if __name__ == "__main__":
    unittest.main()
