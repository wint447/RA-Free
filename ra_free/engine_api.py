from typing import Literal
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, PositiveInt
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from .database import repository, db_engine
from .database.models import (
    AIModel, Provider, ModelSettings, SystemPrompt, Project, Conversation,
    ContextLog, Usage, GenerationRun,
)
from .ollama_config import preload
from .diagnostics import ProviderError


# 모델별 입력과 출력의 합계 한도를 검증한다.
class Limits(BaseModel, extra="forbid"):
    context_tokens: int = Field(ge=512, le=262144)
    output_tokens: PositiveInt


# 빈 문자열은 해당 로컬 지침을 해제한다.
class Instruction(BaseModel, extra="forbid"):
    scope: Literal["system", "user", "project", "session"]
    target_id: PositiveInt | None = None
    content: str = Field(max_length=4000)


# 모델 설정, 로컬 지침과 원문 없는 사용량 통계를 제공한다.
def router(path):
    routes = APIRouter(prefix="/api/engine", tags=["엔진"])

    # 요청마다 독립된 DB 세션을 연다.
    def store():
        repository.ensure_ready(path)
        return Session(db_engine(path))

    # 모델 ID와 현재 적용할 컨텍스트 및 응답 한도를 반환한다.
    @routes.get("/limits")
    def limits():
        with store() as db:
            stmt = (select(AIModel.id, Provider.code, AIModel.name, ModelSettings.context_tokens,
                           ModelSettings.output_tokens).join_from(AIModel, Provider)
                    .join(ModelSettings, ModelSettings.model_id == AIModel.id))
            return [dict(row) for row in db.execute(stmt).mappings()]

    # 입력 공간을 남길 수 있는 모델 예산만 저장한다.
    @routes.put("/limits/{model_id}")
    def set_limits(model_id: int, body: Limits):
        if body.context_tokens < body.output_tokens + 256:
            raise HTTPException(422, "최소 256토큰의 입력 공간이 필요합니다.")
        with store() as db, db.begin():
            if not db.get(AIModel, model_id):
                raise HTTPException(404, "등록되지 않은 모델입니다.")
            db.merge(ModelSettings(model_id=model_id, **body.model_dump()))
        return body

    # 등록된 로컬 지침을 범위별로 조회한다.
    @routes.get("/prompts")
    def prompts():
        with store() as db:
            result = [dict(scope=r.scope, target_id=r.session_id, content=r.content)
                      for r in db.scalars(select(SystemPrompt))]
            result.extend(dict(scope="project", target_id=p.id, content=p.system_prompt)
                          for p in db.scalars(select(Project)) if p.system_prompt)
            return result

    # 개인·공통 지침과 프로젝트·로컬 대화방 지침을 구분해 저장한다.
    @routes.put("/prompts")
    def set_prompt(body: Instruction):
        key = body.target_id
        if (body.scope in ("project", "session")) != (key is not None):
            raise HTTPException(422, "프로젝트와 세션 지침에만 target_id가 필요합니다.")
        content = body.content.strip()
        with store() as db, db.begin():
            if body.scope == "project":
                project = db.get(Project, key)
                if not project:
                    raise HTTPException(404, "프로젝트가 없습니다.")
                project.system_prompt = content
            else:
                if key:
                    room = db.get(Conversation, key)
                    if not room or room.model.provider.code != "ollama":
                        raise HTTPException(404, "로컬 대화방이 없습니다.")
                row = db.scalar(select(SystemPrompt).where(
                    SystemPrompt.scope == body.scope, SystemPrompt.session_id == key))
                if not row and content:
                    db.add(SystemPrompt(scope=body.scope, session_id=key, content=content))
                elif row and content:
                    row.content = content
                elif row:
                    db.delete(row)
        return {"saved": bool(content)}

    # 최근 요청의 예산 추정치와 제공자가 보고한 사용량을 함께 반환한다.
    @routes.get("/stats")
    def stats(limit: int = Query(20, ge=1, le=100)):
        with store() as db:
            stmt = (select(ContextLog.__table__, Usage.input_tokens, Usage.output_tokens,
                           Usage.duration_ms).join(Usage, Usage.message_id == ContextLog.message_id)
                    .order_by(ContextLog.message_id.desc()).limit(limit))
            return [dict(row) for row in db.execute(stmt).mappings()] 
    # 원문과 대화방 이름은 제외하고 모드별 실행 상태와 성능만 노출한다.
    @routes.get("/runs")
    def runs(limit: int = Query(20, ge=1, le=200), mode: Literal["normal", "stream"] | None = None):
        with store() as db:
            columns = [c for c in GenerationRun.__table__.columns
                       if c.name not in {"partial", "session", "owner_pid"}]
            stmt = select(*columns)
            if mode:
                stmt = stmt.where(GenerationRun.mode == mode)
            stmt = stmt.order_by(GenerationRun.created_at.desc(), text("rowid DESC")).limit(limit)
            return [dict(row) for row in db.execute(stmt).mappings()]

    # 중단한 답변은 명시적으로 요청한 경우에만 반환한다.
    @routes.get("/runs/{request_id}/partial")
    def partial(request_id: str):
        with store() as db:
            run = db.get(GenerationRun, request_id)
            if not run or run.status not in ("CANCELLED", "FAILED", "INTERRUPTED"):
                raise HTTPException(404, "중단된 요청이 없습니다.")
            return dict(request_id=request_id, status=run.status, partial=run.partial)

    # 대화 이력을 만들지 않고 로컬 모델을 준비한다.
    @routes.post("/preload")
    def warmup():
        try:
            return preload(path)
        except ProviderError as exc:
            raise HTTPException(502, "Ollama 사전 로딩 실패") from exc
        except ValueError as exc:
            raise HTTPException(422, "모델 및 유지 시간 설정을 확인하세요.") from exc
    return routes
