from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, PositiveInt
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from .database import repository, db_engine
from .database.models import (
    AIModel, Provider, ModelSettings, SystemPrompt, Project, Conversation,
    ContextLog, Usage, GenerationRun, ToolCall,
)
from .model_limits import change
from .ollama_config import preload
from .pricing import set_budget, summary
from .diagnostics import ProviderError
from .tools.builtin import TOOLS
from .tools.conflicts import check_preview


# 모델별 입력과 출력의 합계 한도를 검증한다.
class Limits(BaseModel, extra="forbid"):
    context_tokens: int = Field(ge=512, le=262144)
    output_tokens: PositiveInt


# 도구 전체 또는 하나의 사용 여부를 검증한다.
class ToolSwitch(BaseModel, extra="forbid"):
    enabled: bool
    name: str | None = Field(default=None, max_length=64)


# 외부 AI 월 예산을 달러로 받으며 null은 해제한다.
class MonthlyBudget(BaseModel, extra="forbid"):
    limit: float | None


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
                           ModelSettings.output_tokens, ModelSettings.max_context,
                           ModelSettings.token_scale).join_from(AIModel, Provider)
                    .join(ModelSettings, ModelSettings.model_id == AIModel.id))
            return [dict(row) for row in db.execute(stmt).mappings()]

    # 입력 공간을 남길 수 있는 모델 예산만 저장한다.
    @routes.put("/limits/{model_id}")
    def set_limits(model_id: int, body: Limits):
        try:
            change(path, model_id, body.context_tokens, body.output_tokens)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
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
    def runs(limit: int = Query(20, ge=1, le=200), mode: Literal["normal", "stream", "agent"] | None = None):
        with store() as db:
            columns = [c for c in GenerationRun.__table__.columns
                       if c.name not in {"partial", "session", "owner_pid"}]
            stmt = select(*columns)
            if mode:
                stmt = stmt.where(GenerationRun.mode == mode)
            tie = GenerationRun.request_id.desc() if db.get_bind().dialect.name == "postgresql" else text("rowid DESC")
            stmt = stmt.order_by(GenerationRun.created_at.desc(), tie).limit(limit)
            return [dict(row) for row in db.execute(stmt).mappings()]

    # 외부 AI의 모델별·날짜별 사용량과 추정 비용, 예산 현황을 반환한다.
    @routes.get("/costs")
    def costs():
        return summary(path)

    # 선택한 프로젝트에서 저장된 원본과 현재 파일을 비교한다.
    @routes.get("/previews/{preview_id}/check")
    def compare_preview(preview_id: int, project_id: int, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return check_preview(path, project_id, preview_id)

    # 현재 도구 설정을 조회한다.
    @routes.get("/tools")
    def tools():
        return TOOLS.overview(path)

    # 도구의 사용 여부만 바꾼다. 권한은 코드에서만 정한다.
    @routes.put("/tools")
    def switch_tool(body: ToolSwitch):
        try:
            TOOLS.switch(path, body.enabled, body.name)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        return TOOLS.overview(path)

    # 도구 요청의 권한 판정과 결과를 최신순으로 반환하며 대화 내용일 수 있는 인자는 제외한다.
    @routes.get("/tool-calls")
    def tool_calls(limit: int = Query(20, ge=1, le=200)):
        with store() as db:
            columns = [c for c in ToolCall.__table__.columns if c.name != "arguments"]
            return [dict(row) for row in db.execute(select(*columns).order_by(ToolCall.id.desc()).limit(limit)).mappings()]

    # 외부 AI 월 예산을 저장하거나 해제하고 현황을 반환한다.
    @routes.put("/budget")
    def change_budget(body: MonthlyBudget):
        try:
            set_budget(path, body.limit)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return summary(path)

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
