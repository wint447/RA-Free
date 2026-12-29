import os
from time import monotonic
from .diagnostics import event, request_scope
import sqlite3
from sqlalchemy.exc import SQLAlchemyError
from threading import Lock
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .engine import DB, chat
from .database import repository
from .memory_api import router
from .engine_api import router as engine_router
from .project_api import router as project_router
from .core.token_manager import ContextOverflow
from .providers import PROVIDERS, settings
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


# 지정한 DB를 사용하는 FastAPI 앱과 경로를 구성한다.
def create_app(db=DB):
    app = FastAPI(title="RA-Free", version="0.1.0")
    app.include_router(router(db))
    app.include_router(engine_router(db))
    app.include_router(project_router(db))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    active = set()
    guard = Lock()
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
                settings(name)
                configured = True
            except ValueError:
                configured = False
            items.append(dict(provider=name, model=os.getenv(name.upper() + "_MODEL") or None,
                              configured=configured, local=name == "ollama"))
        return {"default": os.getenv("RA_PROVIDER", "ollama"), "models": items}

    # 동일 세션의 중복 요청을 막고 AI 답변을 반환한다.
    @app.post("/api/chat")
    def ask(body: ChatRequest):
        scope = acquire(body)
        try:
            model, _ = settings(body.provider)
            sources = []
            answer = chat(body.provider, body.session, body.prompt, db, project_id=body.project_id,
                          task=body.task, sources=sources)
            return dict(provider=body.provider, model=model, session=body.session, answer=answer,
                        sources=sources)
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

    # 로컬 모델의 답변을 생성되는 즉시 SSE 이벤트로 전송한다.
    @app.post("/api/chat/stream", response_class=EventResponse,
              responses={400: {"description": "Ollama 이외의 제공자"},
                         409: {"description": "같은 세션에서 생성 중"}})
    async def ask_stream(body: ChatRequest):
        if body.provider != "ollama":
            raise HTTPException(400, "스트리밍은 ollama만 지원합니다.")
        try:
            settings(body.provider)
        except ValueError as exc:
            raise HTTPException(503, str(exc)) from exc
        scope = acquire(body)
        with request_scope() as rid:
            return hub.open(rid, body, lambda: release(scope))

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
    def history(provider: Provider, model: str, session: str,
                project_id: int | None = Query(None, gt=0),
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        return repository.history(db, provider, model, session, limit, offset, project_id=project_id)

    return app
