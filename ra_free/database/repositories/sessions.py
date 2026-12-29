from functools import lru_cache
from sqlalchemy import bindparam, func, select, update
from sqlalchemy.orm import aliased
from sqlalchemy.dialects.sqlite import insert
from ..models import AIModel, Conversation, Message, Provider
from .memories import room_id
from .messages import pairs


TOUCH = (insert(Conversation.__table__)
         .values(model_id=bindparam("model"), title=bindparam("name"), project_id=bindparam("project"))
         .on_conflict_do_update(set_={"updated_at": func.current_timestamp()})
         .returning(Conversation.id))


# 이어서 쓸 대화방이 있으면 시각만 갱신하고 없으면 새로 만들어 ID를 반환한다.
def touch(db, scope, model_id, project_id=None):
    title = scope[2]
    room = room_id(db, scope, project_id)
    if room is not None:
        db.execute(update(Conversation).where(Conversation.id == room)
                   .values(updated_at=func.current_timestamp()))
        return room
    params = dict(model=model_id, name=title, project=project_id)
    return db.connection().execute(TOUCH, params).scalar_one()


# 페이지 단위로 집계한 뒤 마지막 답변에 사용한 모델과 제공자만 조인한다.
@lru_cache(maxsize=1)
def recent_query():
    pairs_query, _ = pairs()
    page = (pairs_query.with_only_columns(Message.session_id, func.count().label("turns"),
                                          func.max(Message.id).label("latest"))
            .join(Message.session).where(Conversation.project_id.is_not_distinct_from(bindparam("project")))
            .group_by(Message.session_id).order_by(func.max(Message.id).desc())
            .limit(bindparam("size")).offset(bindparam("start")).subquery())
    reply = aliased(Message)
    query = (select(Provider.code.label("provider"), AIModel.name.label("model"),
                    Conversation.title.label("session"), page.c.turns)
             .select_from(Conversation).join(page, page.c.session_id == Conversation.id)
             .join(reply, reply.reply_to == page.c.latest)
             .join(AIModel, AIModel.id == func.coalesce(reply.model_id, Conversation.model_id))
             .join(AIModel.provider).order_by(page.c.latest.desc()))
    return query


# 완료된 질문·답변 쌍만 집계해 최근 대화방부터 보여준다.
def recent(db, limit, offset, project_id=None):
    params = dict(project=project_id, size=limit, start=offset)
    return [dict(row) for row in db.execute(recent_query(), params).mappings()]
