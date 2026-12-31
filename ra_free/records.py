"""저장된 기억, 대화, 프로젝트를 한 번에 조회하고 사용자가 고른 항목만 지운다."""
from pathlib import Path

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from . import paths
from .database import db_engine, repository
from .database.dialect import postgres, write_lock
from .database.models import (AgentStep, AgentTask, AIModel, AnswerSource, ContextLog, Conversation, GenerationRun,
                              Memory, Message, Project, ProjectFile, Provider, Summary, SystemPrompt, ToolCall, Usage)
from .database.repositories import memories
from .database.repositories.runs import alive
from .database.repositories.tasks import live
from .rag.index import wipe

LIMIT = 300


# 화면에 필요한 값만 최신순으로 조회한다. 대화는 첫 질문의 앞부분으로 구분한다.
def overview(path):
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db:
        names = dict(db.execute(select(Project.id, Project.name)).all())
        files = dict(db.execute(select(ProjectFile.project_id, func.count()).group_by(ProjectFile.project_id)).all())
        folders = [dict(id=row.id, name=row.name, root=row.root_path, files=files.get(row.id, 0))
                   for row in db.scalars(select(Project).order_by(Project.id))]
        asked = (select(Message.session_id, func.count().label("turns"), func.min(Message.id).label("first"))
                 .where(Message.role == "user").group_by(Message.session_id).subquery())
        rooms = db.execute(select(Conversation, Provider.code, asked.c.turns, Message.content)
                           .join(Conversation.model).join(AIModel.provider)
                           .outerjoin(asked, asked.c.session_id == Conversation.id)
                           .outerjoin(Message, Message.id == asked.c.first)
                           .order_by(Conversation.updated_at.desc(), Conversation.id.desc()).limit(LIMIT)).all()
        titles = dict(db.execute(select(Conversation.id, Conversation.title)).all())
        notes = db.scalars(select(Memory).order_by(Memory.id.desc()).limit(LIMIT)).all()
        return dict(
            projects=folders,
            chats=[dict(id=room.id, title=room.title, project_id=room.project_id or 0, provider=code,
                        project=names.get(room.project_id, ""), turns=turns or 0, preview=" ".join((first or "").split())[:60])
                   for room, code, turns, first in rooms],
            memories=[dict(id=note.id, content=note.content,
                           owner=names.get(note.project_id) or titles.get(note.session_id) or "모든 대화")
                      for note in notes])


# 모든 대화 또는 한 프로젝트에서 참고할 기억을 추가한다.
def remember(path, content, project):
    content = content.strip() if isinstance(content, str) else ""
    if not 1 <= len(content) <= 500:
        raise ValueError("기억은 1~500자로 입력하세요.")
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db, db.begin():
        if project is not None and db.get(Project, project) is None:
            raise ValueError("프로젝트를 다시 선택하세요.")
        memories.add(db, dict(scope="user" if project is None else "project", project_id=project, content=content))


# 고른 항목 하나를 연결된 기록과 함께 지운다. 중간에 실패하면 모두 되돌린다.
def erase(path, kind, key):
    if kind not in ("memory", "chat", "project") or type(key) is not int or not 0 < key < 2**63:
        raise ValueError("지울 항목을 다시 선택하세요.")
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db, db.begin():
        conn = db.connection()
        if not postgres(conn):
            # 지운 내용이 DB 파일의 빈 공간에 남지 않게 덮어쓴다.
            conn.exec_driver_sql("PRAGMA secure_delete=ON")
        write_lock(conn)
        row = db.get({"memory": Memory, "chat": Conversation, "project": Project}[kind], key)
        if row is None:
            raise ValueError("이미 지워진 항목입니다.")
        if kind == "memory":
            db.delete(row)
        elif kind == "chat":
            erase_chat(db, row)
        else:
            erase_project(db, row)


# 진행 중인 답변이나 작업이 있으면 지우지 않는다.
def require_idle(db, runs, tasks):
    owners = db.scalars(select(GenerationRun.owner_pid).where(
        runs, GenerationRun.status.in_(("PENDING", "GENERATING"))).distinct()).all()
    if any(alive(pid) for pid in owners) or any(live(task) for task in db.scalars(select(AgentTask).where(tasks))):
        raise ValueError("진행 중인 답변이나 작업이 있습니다. 끝난 뒤 다시 시도하세요.")


# 작업과 단계 기록을 지운다. 다른 작업이 참조한 요청은 연결만 끊는다.
def erase_tasks(db, tasks, runs):
    db.execute(delete(AgentStep).where(AgentStep.task_id.in_(select(AgentTask.id).where(tasks))))
    db.execute(delete(AgentTask).where(tasks))
    db.execute(update(AgentStep).where(AgentStep.request_id.in_(select(GenerationRun.request_id).where(runs)))
               .values(request_id=None, preview_id=None))


# 요청 기록을 지운다. 외부 AI 비용과 남겨야 할 파일 복원 정보는 대화 내용 없이 보존한다.
def erase_runs(db, runs, edits):
    chosen = db.scalars(select(GenerationRun.request_id).where(runs)).all()
    for start in range(0, len(chosen), 500):
        batch = chosen[start:start + 500]
        calls = ToolCall.request_id.in_(batch)
        edited = (ToolCall.name == "preview_edit") & (ToolCall.status == "COMPLETED")
        db.execute(delete(ToolCall).where(calls, ~edited) if edits else delete(ToolCall).where(calls))
        db.execute(delete(GenerationRun).where(
            GenerationRun.request_id.in_(batch), GenerationRun.provider == "ollama",
            GenerationRun.request_id.not_in(select(ToolCall.request_id).where(calls))))
        db.execute(update(GenerationRun).where(GenerationRun.request_id.in_(batch))
                   .values(message_id=None, partial=None, session="(삭제된 대화)"))


# 대화방과 메시지, 요약, 출처, 대화방 기억과 지침을 지운다.
def erase_room(db, room):
    replies = select(Message.id).where(Message.session_id == room.id)
    for table in (Usage, ContextLog, AnswerSource):
        db.execute(delete(table).where(table.message_id.in_(replies)))
    db.execute(delete(Summary).where(Summary.session_id == room.id))
    db.execute(delete(Memory).where(Memory.session_id == room.id))
    db.execute(delete(SystemPrompt).where(SystemPrompt.session_id == room.id))
    db.execute(delete(Message).where(Message.session_id == room.id, Message.reply_to.is_not(None)))
    db.execute(delete(Message).where(Message.session_id == room.id))
    db.execute(delete(Conversation).where(Conversation.id == room.id))


# 대화 하나를 지운다. 적용한 파일 변경은 계속 되돌릴 수 있게 한다.
def erase_chat(db, room):
    provider, model = db.execute(select(Provider.code, AIModel.name).join(AIModel.provider)
                                 .where(AIModel.id == room.model_id)).one()
    local = provider == "ollama"
    runs = ((GenerationRun.session == room.title) & (GenerationRun.provider == provider)
            & GenerationRun.project_id.is_not_distinct_from(room.project_id))
    if not local:
        runs &= GenerationRun.model == model
    runs = or_(runs, GenerationRun.message_id.in_(select(Message.id).where(Message.session_id == room.id)))
    tasks = ((AgentTask.session == room.title) & (AgentTask.provider == provider)
             & AgentTask.project_id.is_not_distinct_from(room.project_id))
    require_idle(db, runs, tasks)
    erase_tasks(db, tasks, runs)
    erase_runs(db, runs, True)
    erase_room(db, room)


# 프로젝트 등록과 색인, 대화, 기억, 작업 기록을 지운다. 실제 폴더와 파일은 건드리지 않는다.
def erase_project(db, project):
    key = project.id
    if not paths.PACKAGED and Path(project.root_path) == paths.ROOT:
        raise ValueError("RA-Free 개발 프로젝트는 실행할 때마다 다시 등록되므로 뺄 수 없습니다.")
    runs, tasks = GenerationRun.project_id == key, AgentTask.project_id == key
    require_idle(db, runs, tasks)
    erase_tasks(db, tasks, runs)
    erase_runs(db, runs, False)
    db.execute(update(GenerationRun).where(runs).values(project_id=None))
    for room in db.scalars(select(Conversation).where(Conversation.project_id == key)).all():
        erase_room(db, room)
    db.execute(delete(Memory).where(Memory.project_id == key))
    wipe(db.connection(), key)
    db.execute(delete(Project).where(Project.id == key))
