import json
from select import select
from socket import socket
from time import monotonic
from http.client import HTTPConnection, HTTPException
from .diagnostics import ProviderError
from .ollama_config import options
from .ollama_endpoint import address


# Windows에서 장시간 수신 대기 중에도 취소와 Ctrl+C를 확인한다.
class StreamSocket(socket):
    # HTTP 응답 헤더와 본문 모두 같은 수신 대기 정책을 적용한다.
    def recv_into(self, buffer, nbytes=0, flags=0):
        deadline = monotonic() + 240
        while True:
            self.cancel.check()
            if select([self], [], [], 0.1)[0]:
                return super().recv_into(buffer, nbytes, flags)
            if monotonic() >= deadline:
                raise TimeoutError


# NDJSON의 각 행을 검증하고 마지막 완료 행까지 순서대로 반환한다.
def frames(response):
    while True:
        line = response.readline(1048577)
        if not line:
            raise ProviderError("STREAM_INTERRUPTED", "완료 신호 전에 연결이 종료되었습니다.")
        if len(line) > 1048576:
            raise ProviderError("STREAM_INVALID_RESPONSE", "응답 조각이 너무 큽니다.")
        if not line.strip():
            continue
        data = json.loads(line)
        if not isinstance(data, dict):
            raise ValueError
        if "error" in data:
            raise ProviderError("STREAM_MODEL", "모델에서 생성 오류가 발생했습니다.")
        message = data.get("message", {})
        if not isinstance(message, dict) or type(data.get("done")) is not bool:
            raise ValueError
        if message.get("tool_calls"):
            yield "TOOL_CALLS", {"calls": message["tool_calls"]}
        content = message.get("content", "")
        if not isinstance(content, str):
            raise ValueError
        if content:
            yield "DELTA", {"content": content}
        if data["done"]:
            yield "USAGE", metrics(data)
            return


# Ollama의 나노초 단위 통계와 실제 생성 토큰 수를 변환한다.
def metrics(data):
    # 모델이 보고하지 않은 수치는 결측값으로 유지한다.
    def number(key):
        value = data.get(key)
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError
        return value

    duration, load, count = number("eval_duration"), number("load_duration"), number("eval_count")
    reason = data.get("done_reason")
    prompt_time, inputs = number("prompt_eval_duration"), number("prompt_eval_count")
    return dict(input_tokens=inputs, output_tokens=count,
                prompt_eval_ms=round(prompt_time / 1e6) if prompt_time is not None else None,
                prompt_tokens_per_second=round(inputs * 1e9 / prompt_time, 2) if prompt_time and inputs is not None else None,
                generation_ms=round(duration / 1e6) if duration is not None else None,
                load_ms=round(load / 1e6) if load is not None else None,
                tokens_per_second=round(count * 1e9 / duration, 2) if duration and count is not None else None,
                finish_reason=reason if reason in ("stop", "length") else "unknown")


# 취소와 소비자 종료 시 응답 본문과 연결을 모두 닫는다. 도구 결과를 더한 대화는 messages로 받는다.
def stream(model, context, cancel, messages=None, tools=None):
    body = dict(model=model, messages=messages or context.messages, stream=True, **options(context.budget))
    if tools:
        body["tools"] = tools
    conn = HTTPConnection(*address(), timeout=5)
    try:
        cancel.check()
        conn.sock = StreamSocket()
        conn.sock.cancel = cancel
        conn.sock.settimeout(5)
        conn.sock.connect(address())
        with cancel.attached(conn.sock):
            conn.request("POST", "/api/chat", json.dumps(body).encode(),
                         {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                if response.status != 200:
                    code = "MODEL_NOT_FOUND" if response.status == 404 else "MODEL_HTTP"
                    raise ProviderError(code, "모델 호출 실패", response.status)
                yield from frames(response)
    except TimeoutError as exc:
        raise ProviderError("STREAM_TIMEOUT", "응답 시간 초과") from exc
    except (OSError, HTTPException) as exc:
        raise ProviderError("STREAM_CONNECTION", "모델 연결 실패") from exc
    except (ValueError, OverflowError) as exc:
        raise ProviderError("STREAM_INVALID_RESPONSE", "잘못된 응답 형식") from exc
    finally:
        conn.close()
