"""Gemini의 SSE 응답을 공통 스트리밍 조각으로 변환한다."""
from contextlib import suppress
from http.client import HTTPException
import json
from queue import Empty, Queue
from socket import SHUT_RDWR
from threading import Event, Thread

from . import providers
from .diagnostics import ProviderError

LIMIT = 1048576


# 빈 줄로 구분된 data 행을 모아 JSON 객체로 반환한다.
def frames(response):
    lines = []
    while True:
        line = response.readline(LIMIT + 1)
        # 구분 없이 계속 들어오는 비정상 응답이 메모리를 채우지 않게 한다.
        if len(line) + sum(map(len, lines)) > LIMIT or len(lines) > 1000:
            raise ProviderError("MODEL_RESPONSE", "응답 조각이 너무 큽니다.")
        if line.startswith(b"data:"):
            lines.append(line[5:].strip())
        elif not line.strip() and lines:
            data = json.loads(b"\n".join(lines))
            if not isinstance(data, dict):
                raise ValueError
            yield data
            lines = []
        if not line:
            return


# 조각에서 생각 과정을 제외한 본문과 종료 이유를 꺼낸다.
def content(data):
    if "error" in data:
        raise ProviderError("MODEL_HTTP", "생성 중 서버 오류", reason=providers.error_reason(json.dumps(data)))
    candidate = (data.get("candidates") or [{}])[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    return text, candidate.get("finishReason")


# 정상 종료에서만 본문과 사용량을 확정하고, 중간에 끊긴 사용량은 비용으로 쓰지 않는다.
def answer(response):
    source, reason, received = {}, None, False
    for data in frames(response):
        # 조각마다 사용량이 오더라도 더하지 않고 마지막 값만 쓴다.
        source = data.get("usageMetadata") or source
        text, finish = content(data)
        reason = finish or reason
        if text:
            received = received or bool(text.strip())
            yield "DELTA", {"content": text}
        if (data.get("promptFeedback") or {}).get("blockReason"):
            reason = "SAFETY"
    if reason is None:
        raise ProviderError("MODEL_INTERRUPTED", "완료 신호 전에 연결이 종료되었습니다.")
    yield "USAGE", providers.external_usage("gemini", dict(usageMetadata=source,
                                                           candidates=[dict(finishReason=reason)]))
    # 차단되었거나 본문 없이 끝난 답변은 사용량만 남기고 대화로 저장하지 않는다.
    if reason not in ("STOP", "MAX_TOKENS") or not received:
        raise ProviderError("MODEL_RESPONSE", "완성된 답변이 없습니다.")


# 수신은 별도 스레드에 맡기고 0.1초마다 취소를 확인하며 조각을 순서대로 전달한다.
def stream(model, context, cancel):
    conn, path, headers, body = providers.gemini_request(model, context.messages, context.budget, True)
    items, stopped = Queue(), Event()

    # 네트워크 예외를 기존 외부 AI 오류 코드로 바꾼다.
    def receive():
        try:
            conn.connect()
            # 연결하는 동안 취소되었으면 본문을 보내지 않는다.
            if stopped.is_set():
                return
            conn.request("POST", path, json.dumps(body).encode(), headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise providers.http_error("gemini", response.status, response.read())
                for item in answer(response):
                    items.put(item)
            items.put(None)
        except ProviderError as exc:
            items.put(exc)
        except TimeoutError:
            items.put(ProviderError("MODEL_TIMEOUT", "gemini 응답 시간 초과"))
        except (OSError, HTTPException):
            items.put(ProviderError("MODEL_CONNECTION", "gemini 연결 실패"))
        except Exception:
            items.put(ProviderError("MODEL_RESPONSE", "gemini 응답을 처리할 수 없습니다."))
        finally:
            conn.close()

    cancel.check()
    Thread(target=receive, daemon=True).start()
    try:
        while True:
            try:
                item = items.get(timeout=0.1)
            except Empty:
                cancel.check()
                continue
            if item is None:
                return
            if isinstance(item, ProviderError):
                raise item
            yield item
    finally:
        # 중단하면 연결을 끊어 서버가 남은 답변을 더 만들지 않게 알린다.
        stopped.set()
        sock = conn.sock
        if sock is not None:
            with suppress(OSError, ValueError):
                sock.shutdown(SHUT_RDWR)
