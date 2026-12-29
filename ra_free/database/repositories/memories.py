from sqlalchemy import select, or_
from ..models import Memory, Conversation, AIModel, Provider, Project


# 현재 제공자, 모델, 프로젝트, 제목이 모두 일치하는 대화방을 찾는다.
def room_id(db, scope, project_id):
    provider, model, title = scope
    return db.scalar(select(Conversation.id).join(Conversation.model).join(AIModel.provider)
                     .where(Provider.code == provider, AIModel.name == model,
                            Conversation.title == title, Conversation.project_id == project_id))


# 로컬 대화방에 적용 가능한 기억만 검색 대상으로 반환한다.
def applicable(db, sid, pid):
    clauses = [Memory.scope == "user"]
    if pid is not None:
        clauses.append(Memory.project_id == pid)
    if sid is not None:
        clauses.append(Memory.session_id == sid)
    return db.scalars(select(Memory).where(or_(*clauses)))


# 경로와 대화 내용은 제외하고 기억을 등록할 대상의 ID를 제공한다.
def targets(db):
    projects = select(Project.id, Project.name)
    rooms = (select(Conversation.id, Conversation.title, Conversation.project_id, AIModel.name)
             .join(Conversation.model).join(AIModel.provider).where(Provider.code == "ollama"))
    return {"projects": [dict(r) for r in db.execute(projects).mappings()],
            "sessions": [dict(r) for r in db.execute(rooms).mappings()]}


# 선택한 한 범위에서만 기억을 조회한다.
def listing(db, scope, project_id, session_id, search, limit, offset):
    query = select(Memory).where(Memory.scope == scope, Memory.project_id == project_id,
                                 Memory.session_id == session_id)
    if search:
        query = query.where(Memory.content.icontains(search, autoescape=True))
    return db.scalars(query.order_by(Memory.importance.desc(), Memory.id.desc())
                      .limit(limit).offset(offset)).all()


# 기억의 원본을 등록하고 생성된 ID를 반환한다.
def add(db, values):
    row = Memory(**values)
    db.add(row)
    db.flush()
    return row


# 수정과 삭제는 기존 ID에만 적용하며 기억의 공유 범위를 변경하지 않는다.
def change(db, key, values=None):
    row = db.get(Memory, key)
    if row is None:
        return None
    if values is None:
        db.delete(row)
    else:
        for field in ("content", "importance"):
            if field in values:
                setattr(row, field, values[field])
    return row


# 한 대화방의 기억을 중요도와 최신순으로 조회한다.
def ranked(db, session_id, limit=10):
    return db.scalars(select(Memory).where(Memory.session_id == session_id)
                      .order_by(Memory.importance.desc(), Memory.id.desc()).limit(limit)).all()
