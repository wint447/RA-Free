from functools import lru_cache
from sqlalchemy import bindparam, select
from sqlalchemy.orm import aliased
from ..models import AIModel, AnswerSource, Conversation, Message, Project, Provider
from ...rag.verification import file_state


# 질문과 답변의 연결을 ORM에 맡기고 한 번의 커밋으로 저장한다.
def add_pair(db, session_id, prompt, answer):
    question = Message(session_id=session_id, role="user", content=prompt)
    reply = Message(session_id=session_id, role="assistant", content=answer, question=question)
    db.add_all([question, reply])
    return reply


# 질문과 답변 조인에 사용하는 별칭과 조건을 재사용한다.
@lru_cache(maxsize=1)
def pairs():
    reply = aliased(Message)
    return (select(Message.id, Message.session_id).select_from(Message)
            .join(Message.answer.of_type(reply))
            .where(Message.role == "user", reply.role == "assistant")), reply


# SQL 구조만 재사용하고 실제 대화 내용과 검색값은 캐시하지 않는다.
@lru_cache(maxsize=1)
def history_query():
    query, reply = pairs()
    query = (query.with_only_columns(Message.id, Message.content.label("prompt"), reply.content.label("answer"))
             .join(Message.session).join(Conversation.model).join(AIModel.provider)
             .where(Provider.code == bindparam("provider"), AIModel.name == bindparam("model"),
                    Conversation.title == bindparam("title"),
                    Conversation.project_id.is_not_distinct_from(bindparam("project")))
             .order_by(Message.id.desc()).limit(bindparam("size")).offset(bindparam("start")))
    return query


# 최신 페이지의 대화 쌍을 과거부터 현재 순으로 반환한다.
def history(db, provider, model, title, limit, offset, project_id=None):
    params = dict(provider=provider, model=model, title=title, project=project_id, size=limit, start=offset)
    return [dict(row) for row in db.execute(history_query(), params).mappings()][::-1]


def save_sources(db, reply_id, evidence):
    """실제 입력 예산을 통과한 자료만 응답 번호 순으로 같은 트랜잭션에 넣는다."""
    for number, item in enumerate(evidence, 1):
        db.add(AnswerSource(message_id=reply_id, position=number, path=item["path"],
                            start_line=item["start"], end_line=item["end"],
                            method=item.get("method", "keyword"), sha256=item["sha256"]))


def restore_sources(db, project, rows):
    """현재 페이지의 출처를 한 번에 조회하고 같은 파일은 한 번만 검사한다."""
    turns = {row["id"]: row for row in rows}
    source = AnswerSource
    stmt = (select(Message.reply_to, source.path, source.start_line, source.end_line,
                   source.method, source.sha256, Project.root_path)
            .select_from(source).join(Message, Message.id == source.message_id)
            .join(Message.session).join(Project, Project.id == Conversation.project_id)
            .where(Project.id == project, Message.reply_to.in_(turns))
            .order_by(source.message_id, source.position))
    files = {}
    for item in db.execute(stmt).all():
        if item.path not in files:
            files[item.path] = file_state(item.root_path, item.path)
        status, digest = files[item.path]
        if digest and item.sha256:
            status = "unchanged" if digest == item.sha256 else "changed"
        turns[item.reply_to].setdefault("sources", []).append(dict(
            path=item.path, start=item.start_line, end=item.end_line,
            method=item.method, status=status))
