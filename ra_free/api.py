import os
from time import monotonic, time
from .diagnostics import event, request_scope
import sqlite3
from sqlalchemy.exc import SQLAlchemyError
from threading import Lock
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import external, model_registry as registry
from .pricing import BudgetError, cost
from .diagnostics import ProviderError
from .engine import DB, STREAMING, chat
from .database import repository
from .memory_api import router
from .engine_api import router as engine_router
from .project_api import router as project_router
from .core.token_manager import ContextOverflow
from .providers import PROVIDERS, local_model, settings
from .stream_adapter import EventResponse, StreamHub

Provider = Literal["ollama", "openai", "anthropic", "gemini"]


# 채팅 요청의 제공자, 세션 이름, 질문을 검증한다.
class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: Provider
    task: str | None = Field(default=None, max_length=1000)
    project_id: int | None = Field(default=None, gt=0)
    session: str = Field(default="default", min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=64000)
    # 외부 제공자에 보낼 때만 필요하며 /api/chat/preview가 발급한다.
    approval: str | None = Field(default=None, max_length=100)


# 대화에 사용할 로컬 모델 이름을 검증한다.
class ModelChoice(BaseModel, extra="forbid"):
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


# 모델을 추천받을 질문을 검증한다.
class ModelQuestion(BaseModel, extra="forbid"):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64000)]


# 지정한 DB를 사용하는 FastAPI 앱과 경로를 구성한다.
def create_app(db=DB):
    app = FastAPI(title="RA-Free", version="0.2.0")
    app.include_router(router(db))
    app.include_router(engine_router(db))
    app.include_router(project_router(db))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    active = set()
    guard = Lock()
    used = {}
    hub = StreamHub(db)

    # 일반·스트리밍 요청이 공유하는 세션 점유를 등록한다.
    def acquire(body):
        scope = (body.provider, body.project_id, body.session)
        with guard:
            if scope in active:
                raise HTTPException(409, "이 세션에서 이미 응답을 생성 중입니다.")
            active.add(scope)
        return scope

    # 응답 처리가 끝난 세션의 점유를 해제한다.
    def release(scope):
        with guard:
            active.discard(scope)

    # 실제 인자와 검색어를 제외하고 등록된 경로만 기록한다.
    @app.middleware("http")
    async def log_request(request, call_next):
        with request_scope() as rid:
            start = monotonic()
            try:
                response = await call_next(request)
            except Exception as exc:
                event("http.failed", exc=exc, start=start, status=500)
                response = JSONResponse({"detail": "서버 내부 오류"}, status_code=500)
            else:
                status = response.status_code
                route = getattr(request.scope.get("route"), "path", "unmatched")
                # 스트리밍의 소요 시간은 전체 생성이 아닌 헤더 전송 시점까지만 측정한다.
                sse = response.headers.get("content-type", "").startswith("text/event-stream")
                event("http.headers" if sse else "http", code=f"HTTP_{status}" if status >= 400 else None,
                      route=route, status=status, start=start)
            response.headers["X-Request-ID"] = rid
            return response

    # DB 오류의 내부 정보를 숨기고 503 응답을 반환한다.
    @app.exception_handler(SQLAlchemyError)
    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, exc):
        event("database.failed", exc=exc)
        return JSONResponse({"detail": "대화 저장소 오류"}, status_code=503)

    # 서버가 요청에 응답할 수 있는지 알려준다.
    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    # API 키를 노출하지 않고 제공자별 모델 설정 여부를 알려준다.
    @app.get("/api/models")
    def models():
        items = []
        for name in PROVIDERS:
            try:
                settings(name, db)
                configured = True
            except ValueError:
                configured = False
            model = local_model(db)[0] if name == "ollama" else os.getenv(name.upper() + "_MODEL")
            items.append(dict(provider=name, model=model or None,
                              configured=configured, local=name == "ollama"))
        return {"default": os.getenv("RA_PROVIDER", "ollama"), "models": items}

    # 설치된 로컬 모델과 현재 선택을 모델 로딩 없이 조회한다.
    @app.get("/api/models/local")
    def local_models():
        try:
            return registry.overview(db)
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc

    # 다음 요청부터 사용할 로컬 모델을 저장한다. 진행 중인 답변에는 영향을 주지 않는다.
    @app.put("/api/models/local")
    def choose_model(body: ModelChoice):
        try:
            return {"selected": registry.select(db, body.model)}
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    # 질문을 저장하거나 모델에 보내지 않고 규칙만으로 알맞은 설치 모델을 추천한다.
    @app.post("/api/models/local/recommend")
    def recommend_model(body: ModelQuestion):
        return {"recommendation": registry.suggest(db, body.prompt)}

    # 저장한 선택을 해제하고 .env의 모델을 사용한다.
    @app.delete("/api/models/local")
    def clear_model():
        return {"selected": registry.reset(db) or None}

    # 전송 내용이 승인과 같은지 확인하고 같은 승인을 두 번 쓰지 못하게 한다.
    def approve(body):
        verify = external.verify(body.approval, body.project_id)

        # 만료된 사용 기록은 정리하고 이번 승인을 사용 처리한다.
        def check(scope, context):
            verify(scope, context)
            with guard:
                now = time() * 1000
                for key in [key for key, expires in used.items() if expires < now]:
                    del used[key]
                if body.approval in used:
                    raise external.ApprovalError("이미 사용한 승인입니다. 다시 확인해 주세요.")
                used[body.approval] = int(body.approval.partition(".")[0])
        return check

    # 네트워크를 쓰지 않고 외부로 보낼 전체 내용과 예상 비용, 일회용 승인값을 반환한다.
    @app.post("/api/chat/preview")
    def preview_external(body: ChatRequest):
        if body.provider == "ollama":
            raise HTTPException(400, "로컬 모델은 전송 확인이 필요하지 않습니다.")
        try:
            return external.preview(db, body.provider, body.session, body.prompt, body.project_id, body.task)
        except BudgetError as exc:
            raise HTTPException(402, str(exc)) from exc
        except ContextOverflow as exc:
            raise HTTPException(413, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, "프로젝트가 없습니다.") from exc
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc

    # 동일 세션의 중복 요청을 막고 AI 답변을 반환한다. 외부 제공자는 승인값이 있어야 한다.
    @app.post("/api/chat", responses={409: {"description": "생성 중인 세션 또는 맞지 않는 승인"},
                                      402: {"description": "월 예산 초과"},
                                      428: {"description": "외부 전송 확인 필요"}})
    def ask(body: ChatRequest):
        scope = acquire(body)
        try:
            model, _ = settings(body.provider, db)
            outside = body.provider != "ollama"
            if outside and not body.approval:
                raise HTTPException(428, "외부로 전송할 내용을 /api/chat/preview에서 먼저 확인하세요.")
            sources, stats = [], {}
            answer = chat(body.provider, body.session, body.prompt, db, project_id=body.project_id,
                          task=body.task, sources=sources, check=approve(body) if outside else None, stats=stats)
            result = dict(provider=body.provider, model=model, session=body.session, answer=answer,
                          sources=sources)
            if outside:
                tokens = stats.get("input_tokens"), stats.get("output_tokens")
                result["usage"] = dict(input_tokens=tokens[0], output_tokens=tokens[1],
                                       estimated_cost=cost(body.provider, model, *tokens))
            return result
        except external.ApprovalError as exc:
            raise HTTPException(409, str(exc)) from exc
        except BudgetError as exc:
            raise HTTPException(402, str(exc)) from exc
        except ContextOverflow as exc:
            raise HTTPException(413, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, "프로젝트가 없습니다.") from exc
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(502, "모델 호출 실패") from exc
        finally:
            release(scope)

    # 답변을 생성되는 즉시 SSE 이벤트로 전송한다. 외부 제공자는 승인값이 있어야 한다.
    @app.post("/api/chat/stream", response_class=EventResponse,
              responses={400: {"description": "실시간 출력을 지원하지 않는 제공자"},
                         409: {"description": "같은 세션에서 생성 중"},
                         428: {"description": "외부 전송 확인 필요"}})
    async def ask_stream(body: ChatRequest):
        if body.provider not in STREAMING:
            raise HTTPException(400, "스트리밍은 " + ", ".join(STREAMING) + "만 지원합니다.")
        outside = body.provider != "ollama"
        if outside and not body.approval:
            raise HTTPException(428, "외부로 전송할 내용을 /api/chat/preview에서 먼저 확인하세요.")
        try:
            await run_in_threadpool(settings, body.provider, db)
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        scope = acquire(body)
        with request_scope() as rid:
            return hub.open(rid, body, lambda: release(scope), approve(body) if outside else None)

    # 현재 서버에서 생성 중인 요청만 취소하고 이미 저장 중이면 거절한다.
    @app.post("/api/chat/stream/{request_id}/cancel", status_code=202)
    def cancel_stream(request_id: str):
        result = hub.cancel(request_id)
        if result == "unknown":
            raise HTTPException(404, "진행 중인 스트리밍 요청이 없습니다.")
        if result == "late":
            raise HTTPException(409, "이미 저장 또는 종료 처리 중인 요청입니다.")
        return {"request_id": request_id, "status": "cancelling"}

    # 최근 대화 순으로 세션 목록을 반환한다.
    @app.get("/api/sessions")
    def sessions(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                 project_id: int | None = Query(None, gt=0)):
        return repository.sessions(db, limit, offset, project_id=project_id)

    # 선택한 세션의 대화 내역을 페이지 단위로 반환한다.
    @app.get("/api/history")
    def history(provider: Provider, session: str, model: str | None = None,
                project_id: int | None = Query(None, gt=0),
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        # 로컬 대화방은 모델과 관계없이 이어지므로 외부 제공자만 모델로 구분한다.
        if provider != "ollama" and not model:
            raise HTTPException(422, "외부 제공자는 model을 지정하세요.")
        return repository.history(db, provider, model, session, limit, offset, project_id=project_id)

    return app
