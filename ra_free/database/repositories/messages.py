from functools import lru_cache
from sqlalchemy import bindparam, select
from sqlalchemy.orm import aliased
from ..models import AIModel, Conversation, Message, Provider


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
