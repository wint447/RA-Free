import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from sqlalchemy.exc import IntegrityError
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session
from ra_free.database.models import Base, Project, Conversation, Memory, Message
from ra_free.database.repositories.memories import ranked
from ra_free.database import initialize, db_engine, backup, repository


# DB 초기화, 트랜잭션, 복원을 검증한다.
class DatabaseTests(unittest.TestCase):
    # 실제 마이그레이션의 모든 업무 컬럼이 ORM에 포함됐는지 확인한다.
    def test_mapping(self):
        schema = inspect(db_engine(self.path))
        # 검색 전용 가상 테이블은 ORM으로 다루지 않는다.
        names = {n for n in schema.get_table_names() if not n.startswith("chunk_search")}
        self.assertEqual(names - {"alembic_version"}, set(Base.metadata.tables))
        for table in Base.metadata.sorted_tables:
            self.assertEqual(set(table.columns.keys()), {c["name"] for c in schema.get_columns(table.name)})

    # 같은 이름의 일반 대화와 프로젝트 대화를 분리하고 양방향 관계를 확인한다.
    def test_relationships(self):
        engine = db_engine(self.path)
        with Session(engine) as db:
            pid = db.scalar(select(Project.id))
        repository.save(self.path, self.scope, "general", "a", 2)
        repository.save(self.path, self.scope, "private", "b", 3, project_id=pid)
        self.assertEqual(repository.history(self.path, *self.scope)[0]["prompt"], "general")
        self.assertEqual(repository.sessions(self.path, 10, 0, project_id=pid)[0]["turns"], 1)
        with Session(engine) as db:
            project = db.get(Project, pid)
            room = project.sessions[0]
            self.assertIs(room.project, project)
            self.assertIn(room, room.model.sessions)
            self.assertIn(room.model, room.model.provider.models)
            q, a = room.messages
            self.assertEqual(q.content, "private")
            self.assertIs(a.question, q)
            self.assertIs(q.answer, a)
            self.assertIs(a.usage.message, a)
            self.assertEqual(a.usage.duration_ms, 3)
            room.memories.append(Memory(content="memo"))
            self.assertIs(ranked(db, room.id)[0].session, room)

    # 다른 대화방의 질문에 답변을 연결하면 DB가 거부해야 한다.
    def test_cross_session_reply(self):
        repository.save(self.path, self.scope, "q", "a", 1)
        repository.save(self.path, (*self.scope[:2], "other"), "x", "y", 2)
        with Session(db_engine(self.path)) as db:
            first, second = db.scalars(select(Conversation).order_by(Conversation.id)).all()
            q = Message(session=first, role="user", content="new")
            db.add(Message(session=second, question=q, role="assistant", content="bad"))
            with self.assertRaises(IntegrityError):
                db.flush()

    # 테스트마다 독립된 임시 DB를 준비한다.
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / "test.db"
        self.scope = ("ollama", "qwen3:4b-instruct", "demo")
        initialize(self.path)

    # 초기 데이터 중복 방지와 저장 실패 시 전체 롤백을 확인한다.
    def test_seed_and_rollback(self):
        initialize(self.path)
        with self.assertRaises(IntegrityError):
            repository.save(self.path, self.scope, "q", "a", -1)
        with db_engine(self.path).connect() as conn:
            run = conn.exec_driver_sql
            self.assertEqual(run("pragma foreign_keys").scalar(), 1)
            self.assertEqual(run("select count(*) from providers").scalar(), 4)
            for table in ("sessions", "messages", "usage_logs"):
                self.assertEqual(run(f"select count(*) from {table}").scalar(), 0)

    # 백업에서 대화를 복원하고 기존 파일 덮어쓰기가 차단되는지 확인한다.
    def test_restore(self):
        repository.save(self.path, self.scope, "질문", "답변", 123)
        copy = backup(self.path)
        restored = backup(copy, self.path.with_name("restored.db"))
        self.assertEqual(repository.history(restored, *self.scope)[0]["answer"], "답변")
        with self.assertRaises(FileExistsError):
            backup(copy, self.path)
