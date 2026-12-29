import json
import os
from .diagnostics import ProviderError
from .ollama_config import options
from .ollama_stream import metrics
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import quote

PROVIDERS = ("ollama", "openai", "anthropic", "gemini")


# 제공자별 모델명과 필요한 API 키를 확인한다.
def settings(provider):
    if provider not in PROVIDERS:
        raise ValueError("지원하지 않는 제공자입니다.")
    prefix = provider.upper()
    model = os.getenv(prefix + "_MODEL", "").strip()
    key = "" if provider == "ollama" else os.getenv(prefix + "_API_KEY", "").strip()
    if not model:
        raise ValueError(f"{prefix}_MODEL 설정이 필요합니다.")
    if provider != "ollama" and not key:
        raise ValueError(f"{prefix}_API_KEY 설정이 필요합니다.")
    return model, key


# 제공자별 요청 형식으로 메시지를 전송하고 답변 본문을 추출한다.
def complete(provider, messages, *, budget=None, usage=None):
    model, key = settings(provider)
    headers = {"Content-Type": "application/json"}
    system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
    turns = messages[1:] if system else messages
    body = dict(model=model, messages=messages, stream=False)
    if provider == "ollama":
        conn = HTTPConnection("127.0.0.1", 11434, timeout=240)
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
        conn = HTTPSConnection("generativelanguage.googleapis.com", timeout=120)
        path = "/v1beta/models/" + quote(model, safe="") + ":generateContent"
        headers["x-goog-api-key"] = key
        body = {"contents": [
            {"role": "model" if m["role"] == "assistant" else "user",
             "parts": [{"text": m["content"]}]} for m in turns
        ]}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if budget:
            body["generationConfig"] = {"maxOutputTokens": budget.output}
    try:
        conn.request("POST", path, json.dumps(body).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            code = {401: "MODEL_AUTH", 403: "MODEL_AUTH", 404: "MODEL_NOT_FOUND",
                    429: "MODEL_RATE_LIMIT"}.get(response.status, "MODEL_HTTP")
            raise ProviderError(code, f"{provider} HTTP {response.status}", response.status)
        data = json.load(response)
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
        if usage is not None:
            if provider == "ollama":
                usage.update(metrics(data))
                return answer
            source, key_in, key_out = {
                "ollama": (data, "prompt_eval_count", "eval_count"),
                "openai": (data.get("usage"), "prompt_tokens", "completion_tokens"),
                "anthropic": (data.get("usage"), "input_tokens", "output_tokens"),
                "gemini": (data.get("usageMetadata"), "promptTokenCount", "candidatesTokenCount"),
            }[provider]
            if source:
                usage.update(input_tokens=source.get(key_in), output_tokens=source.get(key_out))
        return answer
    except TimeoutError as exc:
        raise ProviderError("MODEL_TIMEOUT", f"{provider} 응답 시간 초과") from exc
    except (OSError, HTTPException) as exc:
        raise ProviderError("MODEL_CONNECTION", f"{provider} 연결 실패") from exc
    except (KeyError, TypeError, IndexError, ValueError, AttributeError) as exc:
        raise ProviderError("MODEL_RESPONSE", f"{provider} 응답을 처리할 수 없습니다.") from exc
    finally:
        conn.close()
