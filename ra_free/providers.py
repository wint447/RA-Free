from concurrent.futures import Future, wait
import json
import os
import re
from threading import Thread
from time import monotonic
from .diagnostics import ProviderError
from .ollama_config import options
from .ollama_endpoint import address
from .ollama_stream import metrics
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import quote
from .database import db_engine, repository
from .database.repositories import settings as store

PROVIDERS = ("ollama", "openai", "anthropic", "gemini")
LOCAL_MODEL = "ollama_model"


# 저장한 선택을 .env보다 먼저 적용하고 값의 출처를 함께 반환한다.
def local_model(path=None):
    if path is not None:
        repository.ensure_ready(path)
        with db_engine(path).connect() as db:
            saved = store.get(db, LOCAL_MODEL)
        if saved:
            return saved, "saved"
    name = os.getenv("OLLAMA_MODEL", "").strip()
    return name, "env" if name else None


# 제공자별 모델명과 필요한 API 키를 확인한다. DB 경로가 있으면 저장한 로컬 모델을 우선한다.
def settings(provider, path=None):
    if provider not in PROVIDERS:
        raise ValueError("지원하지 않는 제공자입니다.")
    prefix = provider.upper()
    model = local_model(path)[0] if provider == "ollama" else os.getenv(prefix + "_MODEL", "").strip()
    key = "" if provider == "ollama" else os.getenv(prefix + "_API_KEY", "").strip()
    if not model:
        raise ValueError(f"{prefix}_MODEL 설정이 필요합니다.")
    if provider != "ollama" and not key:
        raise ValueError(f"{prefix}_API_KEY 설정이 필요합니다.")
    return model, key


# 답변이 비어도 요금은 발생할 수 있으므로 본문보다 먼저 사용량과 종료 이유를 읽는다.
def external_usage(provider, data):
    if provider == "gemini":
        source = data.get("usageMetadata") or {}
        reason = (data.get("candidates") or [{}])[0].get("finishReason")
        inputs, outputs = source.get("promptTokenCount"), source.get("candidatesTokenCount")
        # 생각 토큰은 답변 토큰과 따로 보고되지만 출력 요금에 포함된다.
        if source:
            outputs = (outputs or 0) + (source.get("thoughtsTokenCount") or 0)
    elif provider == "openai":
        source = data.get("usage") or {}
        reason = data["choices"][0].get("finish_reason")
        inputs, outputs = source.get("prompt_tokens"), source.get("completion_tokens")
    else:
        source, reason = data.get("usage") or {}, data.get("stop_reason")
        inputs, outputs = source.get("input_tokens"), source.get("output_tokens")
    return dict(input_tokens=inputs, output_tokens=outputs,
                finish_reason="length" if reason in ("MAX_TOKENS", "length", "max_tokens") else "stop")


# Windows에서는 소켓을 닫아도 수신 대기가 풀리지 않으므로 전송을 별도 스레드에 맡기고 취소를 0.1초마다 확인한다.
def interruptible(job, cancel, seconds=None):
    result = Future()
    limit = None if seconds is None else monotonic() + seconds

    # 작업의 결과나 예외를 기다리는 쪽에 그대로 전달한다.
    def run():
        try:
            result.set_result(job())
        except BaseException as exc:
            result.set_exception(exc)

    Thread(target=run, daemon=True).start()
    while not wait([result], 0.1).done:
        cancel.check()
        if limit is not None and monotonic() >= limit:
            raise TimeoutError
    return result.result()


# 오류 응답에서 분류용 사유 이름만 꺼낸다. 설명 원문은 키나 질문이 섞일 수 있어 사용하지 않는다.
def error_reason(raw):
    try:
        error = json.loads(raw)["error"]
        return error.get("status") or error.get("type")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


# HTTP 상태를 분류 코드로 바꾼다. 응답 원문은 기록하지 않는다.
def http_error(provider, status, raw):
    code = {401: "MODEL_AUTH", 403: "MODEL_AUTH", 404: "MODEL_NOT_FOUND",
            429: "MODEL_RATE_LIMIT", 503: "MODEL_BUSY", 529: "MODEL_BUSY"}.get(status, "MODEL_HTTP")
    # Gemini는 잘못된 키를 400으로 알린다.
    if status == 400 and b"API_KEY_INVALID" in raw:
        code = "MODEL_AUTH"
    # 하루·무료 한도 소진은 잠시 후 풀리는 분당 제한과 구분한다.
    if status == 429 and (b"PerDay" in raw or b"insufficient_quota" in raw):
        code = "MODEL_QUOTA"
    return ProviderError(code, f"{provider} HTTP {status}", status, error_reason(raw))


# 일반 응답과 스트리밍이 같은 내용을 보내도록 Gemini 요청을 한곳에서 만든다.
def gemini_request(model, messages, budget=None, streaming=False):
    system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
    body = {"contents": [{"role": "model" if m["role"] == "assistant" else "user",
                          "parts": [{"text": m["content"]}]} for m in (messages[1:] if system else messages)]}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if budget:
        body["generationConfig"] = {"maxOutputTokens": budget.output}
    # 생각 토큰도 출력 요금과 한도에 포함되므로 지원 모델에서는 가장 낮은 단계를 쓴다.
    if re.match(r"gemini-[3-9]", model):
        body.setdefault("generationConfig", {})["thinkingConfig"] = {"thinkingLevel": "low"}
    action = ":streamGenerateContent?alt=sse" if streaming else ":generateContent"
    headers = {"Content-Type": "application/json", "x-goog-api-key": settings("gemini")[1]}
    return (HTTPSConnection("generativelanguage.googleapis.com", timeout=120),
            "/v1beta/models/" + quote(model, safe="") + action, headers, body)


# 제공자별 요청 형식으로 메시지를 전송하고 답변 본문을 추출한다.
def complete(provider, messages, *, model=None, budget=None, usage=None, cancel=None):
    # 컨텍스트를 구성한 모델을 그대로 써서 생성 중 선택이 바뀌어도 섞이지 않게 한다.
    if provider == "ollama" and model:
        key = ""
    else:
        configured, key = settings(provider)
        model = model or configured
    headers = {"Content-Type": "application/json"}
    system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
    turns = messages[1:] if system else messages
    body = dict(model=model, messages=messages, stream=False)
    if provider == "ollama":
        conn = HTTPConnection(*address(), timeout=240)
        body.update(options(budget))
        path = "/api/chat"
    elif provider == "openai":
        conn = HTTPSConnection("api.openai.com", timeout=120)
        path = "/v1/chat/completions"
        if budget:
            body["max_completion_tokens"] = budget.output
        headers["Authorization"] = "Bearer " + key
    elif provider == "anthropic":
        conn = HTTPSConnection("api.anthropic.com", timeout=120)
        path = "/v1/messages"
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        body["max_tokens"] = budget.output if budget else 4096
        body["messages"] = turns
        if system:
            body["system"] = system
    else:
        conn, path, headers, body = gemini_request(model, messages, budget)

    # 연결하는 동안 취소되었으면 본문을 보내지 않는다.
    def exchange():
        if cancel:
            conn.connect()
            cancel.check()
        conn.request("POST", path, json.dumps(body).encode(), headers)
        response = conn.getresponse()
        return response, response.read()

    try:
        response, raw = interruptible(exchange, cancel) if cancel else exchange()
        if response.status != 200:
            raise http_error(provider, response.status, raw)
        data = json.loads(raw)
        if usage is not None and provider != "ollama":
            usage.update(external_usage(provider, data))
        if provider == "ollama":
            answer = data["message"]["content"]
        elif provider == "openai":
            answer = data["choices"][0]["message"]["content"]
        elif provider == "anthropic":
            answer = "".join(b["text"] for b in data["content"] if b["type"] == "text")
        else:
            parts = data["candidates"][0]["content"]["parts"]
            answer = "".join(p["text"] for p in parts if not p.get("thought"))
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError
        if usage is not None and provider == "ollama":
            usage.update(metrics(data))
        return answer
    except TimeoutError as exc:
        raise ProviderError("MODEL_TIMEOUT", f"{provider} 응답 시간 초과") from exc
    except (OSError, HTTPException) as exc:
        raise ProviderError("MODEL_CONNECTION", f"{provider} 연결 실패") from exc
    except (KeyError, TypeError, IndexError, ValueError, AttributeError) as exc:
        raise ProviderError("MODEL_RESPONSE", f"{provider} 응답을 처리할 수 없습니다.") from exc
    finally:
        conn.close()
