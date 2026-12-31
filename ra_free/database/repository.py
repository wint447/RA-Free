from functools import lru_cache
from sqlalchemy.orm import Session
from . import db_engine, initialize
from .models import ModelSettings, ContextLog, Summary
from .repositories import messages, models, sessions as conversations, settings, usage


# 같은 경로에서 초기화와 마이그레이션을 반복하지 않는다.
@lru_cache(maxsize=16)
def ensure_ready(path):
    initialize(path)


# 대화 이력의 기본 조회량을 적용하고 호출자에게 결과만 반환한다.
def history(path, provider, model, session, limit=None, offset=0, *, project_id=None):
    ensure_ready(path)
    with db_engine(path).connect() as db:
        if limit is None:
            limit = settings.history_turns(db)
        rows = messages.history(db, provider, model, session, limit, offset, project_id)
        if project_id is not None and rows:
            messages.restore_sources(db, project_id, rows)
        return rows


# 요청한 프로젝트의 대화방 목록을 조회한다.
def sessions(path, limit, offset, *, project_id=None):
    ensure_ready(path)
    with db_engine(path).connect() as db:
        return conversations.recent(db, limit, offset, project_id)


# 대화방, 질문, 답변, 사용량을 모두 저장하거나 함께 취소한다.
def save(path, scope, prompt, answer, duration_ms, *, project_id=None, context=None, tokens=None, run=None):
    ensure_ready(path)
    provider, model, _ = scope
    with Session(db_engine(path)) as db, db.begin():
        model_id = models.resolve(db, provider, model)
        sid = conversations.touch(db, scope, model_id, project_id)
        reply = messages.add_pair(db, sid, prompt, answer, model_id)
        tokens = tokens or {}
        usage.record(db, reply, duration_ms, tokens.get("input_tokens"), tokens.get("output_tokens"))
        if run:
            db.flush()
            run.finish("COMPLETED", db=db, message_id=reply.id)
        if context:
            db.flush()
            if db.get(ModelSettings, model_id) is None:
                db.add(ModelSettings(model_id=model_id, context_tokens=context.budget.context,
                                     output_tokens=context.budget.output))
                db.flush()
            if provider == "ollama":
                models.raise_scale(db, model_id, context.stats["estimated_input"], tokens.get("input_tokens"))
            db.add(ContextLog(message_id=reply.id, **context.stats))
            messages.save_sources(db, reply.id, context.evidence)
            if context.summary:
                through_id, content = context.summary
                db.merge(Summary(session_id=sid, through_id=through_id, content=content))
        # 출처를 다시 열 때 최신 대화가 아니라 이 답변과 짝을 이루는 질문을 찾는다.
        if context and context.evidence:
            return reply.reply_to
