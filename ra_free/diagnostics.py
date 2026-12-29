"""대화 원문, 경로 인자, 예외 메시지를 저장하지 않는 일별 진단 로그."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
from time import monotonic
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError
from .core.cancellation import Cancelled
from .core.token_manager import ContextOverflow

LOG_DIR = Path(__file__).resolve().parents[1] / "logs"
_request = ContextVar("request_id", default=None)
_cleaned = None
_log_write = Lock()
# 제공자가 보내는 오류 중 기록해도 되는 사유 이름. 목록에 없는 값은 원문일 수 있으므로 버린다.
REASONS = {"INVALID_ARGUMENT", "FAILED_PRECONDITION", "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND",
           "RESOURCE_EXHAUSTED", "INTERNAL", "UNAVAILABLE", "DEADLINE_EXCEEDED", "CANCELLED",
           "invalid_request_error", "authentication_error", "permission_error", "not_found_error",
           "rate_limit_error", "insufficient_quota", "api_error", "server_error", "overloaded_error"}
# 에러 로그만 보고도 원인을 알 수 있게 붙이는 고정 설명
DETAILS = {
    "MODEL_BUSY": "AI 서버 과부하로 답변을 받지 못함. 키 오류가 아니며 잠시 후 다시 시도",
    "MODEL_AUTH": "API 키가 잘못되었거나 권한이 없음",
    "MODEL_RATE_LIMIT": "짧은 시간에 요청이 많아 제한됨. 잠시 후 다시 시도",
    "MODEL_QUOTA": "하루 또는 무료 사용 한도 소진. 키 오류가 아니며 초기화를 기다리거나 요금제 확인",
    "TOOL_INVALID": "모델이 보낸 도구 인자가 형식에 맞지 않아 실행하지 않음",
    "TOOL_UNKNOWN": "모델이 등록되지 않은 도구를 요청해 실행하지 않음",
    "TOOL_LIMIT": "한 답변의 도구 사용 횟수를 넘어 실행하지 않음",
    "TOOL_DENIED": "승인되지 않은 도구 작업을 실행하지 않음",
    "BUDGET": "설정한 월 예산을 넘을 수 있어 보내지 않음",
    "MODEL_NOT_FOUND": "모델 이름이 틀렸거나 사용할 수 없음",
    "MODEL_INTERRUPTED": "답변이 끝나기 전에 외부 AI 연결이 종료됨",
    "APPROVAL": "전송 확인이 없거나 만료 또는 내용 변경으로 보내지 않음",
    "MODEL_HTTP": "AI 서버가 요청을 처리하지 못함. status와 reason 확인",
}


# 공급자 오류를 안전한 분류 코드와 HTTP 상태로 전달한다.
class ProviderError(RuntimeError):
    # 응답 본문은 포함하지 않는다.
    def __init__(self, code, message, status=None, reason=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.reason = reason if isinstance(reason, str) and reason in REASONS else None


# 중첩된 엔진 호출과 HTTP 요청에 같은 추적 번호를 사용한다.
@contextmanager
def request_scope(request_id=None):
    token = _request.set(request_id or _request.get() or uuid4().hex[:12])
    try:
        yield _request.get()
    finally:
        _request.reset(token)


# 저장소와 모델, 요청 검증 오류를 유형별로 나눈다.
def classify(exc):
    if isinstance(exc, ProviderError):
        return exc.code
    if isinstance(exc, (SQLAlchemyError, sqlite3.Error)):
        return "DATABASE"
    if isinstance(exc, ContextOverflow):
        return "CONTEXT_LIMIT"
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, LookupError):
        return "LOOKUP"
    if isinstance(exc, ValueError):
        return getattr(exc, "code", "CONFIG_OR_INPUT")
    if isinstance(exc, OSError):
        return "IO"
    return "INTERNAL"


# 자체 생성한 로그만 오늘 포함 30일간 유지한다.
def cleanup(today):
    global _cleaned
    if _cleaned == (LOG_DIR, today):
        return
    cutoff = (today - timedelta(days=29)).isoformat()
    for file in LOG_DIR.glob("*.log"):
        match = re.fullmatch(r"(?:app|error)-(\d{4}-\d{2}-\d{2})\.log", file.name)
        if match and match[1] < cutoff:
            try:
                file.unlink(missing_ok=True)
            except OSError:
                pass
    _cleaned = (LOG_DIR, today)


# 허용된 메타데이터만 한 줄로 기록하며 로그 실패로 채팅을 중단하지 않는다.
def event(name, *, code=None, exc=None, status=None, start=None, provider=None, route=None, metrics=None):
    now = datetime.now().astimezone()
    row = dict(time=now.isoformat(timespec="milliseconds"), pid=os.getpid(),
               request_id=_request.get(), event=name)
    if exc is not None:
        code = code or classify(exc)
        row["exception"] = type(exc).__name__
        if exc.__cause__:
            row["cause"] = type(exc.__cause__).__name__
        frame = exc.__traceback__
        if frame:
            while frame.tb_next:
                frame = frame.tb_next
            row["location"] = f"{Path(frame.tb_frame.f_code.co_filename).name}:{frame.tb_lineno}"
        if isinstance(exc, ProviderError):
            status = exc.status
            if exc.reason:
                row["reason"] = exc.reason
    if status is not None:
        row["status"] = status
    if start is not None:
        row["duration_ms"] = round((monotonic() - start) * 1000)
    if provider in ("ollama", "openai", "anthropic", "gemini"):
        row["provider"] = provider
    if route:
        row["route"] = route
    if metrics:
        for key in ("first_token_ms", "generation_ms", "load_ms", "prompt_eval_ms",
                    "input_tokens", "output_tokens", "tokens_per_second", "prompt_tokens_per_second"):
            if type(metrics.get(key)) in (int, float):
                row[key] = metrics[key]
        if metrics.get("finish_reason") in ("stop", "length", "unknown"):
            row["finish_reason"] = metrics["finish_reason"]
    if code:
        row["code"] = code
        if code in DETAILS:
            row["detail"] = DETAILS[code]
    row["level"] = "ERROR" if code else "INFO"
    kind = "error" if code else "app"
    try:
        LOG_DIR.mkdir(exist_ok=True)
        cleanup(now.date())
        # 동시에 기록하는 HTTP와 스트리밍 스레드의 JSON 행을 분리한다.
        with _log_write, (LOG_DIR / f"{kind}-{now.date()}.log").open("a", encoding="utf8") as out:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


# 실행 구간의 시작, 종료, 실패 위치와 경과 시간을 기록한다. 사용자 중단은 오류로 남기지 않는다.
@contextmanager
def trace(name, provider=None):
    with request_scope():
        start = monotonic()
        event(name + ".start", provider=provider)
        try:
            yield
        except Cancelled:
            event(name + ".cancelled", start=start, provider=provider)
            raise
        except Exception as exc:
            event(name + ".failed", exc=exc, start=start, provider=provider)
            raise
        else:
            event(name + ".done", start=start, provider=provider)
