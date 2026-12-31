import json
import os
import re
from http.client import HTTPConnection, HTTPException
from .diagnostics import ProviderError, trace
from .ollama_endpoint import address


# 일반 응답과 스트리밍 모두 같은 모델 유지 시간과 컨텍스트 설정을 사용한다.
def options(budget):
    keep = os.getenv("RA_KEEP_ALIVE", "10m").strip()
    if not re.fullmatch(r"(?:0|-1|[1-9][0-9]{0,4}[smh])", keep):
        raise ValueError("RA_KEEP_ALIVE 설정을 확인하세요. 예: 10m")
    body = {"keep_alive": int(keep) if keep in ("0", "-1") else keep}
    if budget:
        body["options"] = dict(num_ctx=budget.context, num_predict=budget.output)
    return body


# 응답 원문은 남기지 않고 모델을 불러오지 못한 이유만 구분한다.
def load_error(response):
    text = response.read(4096).decode("utf8", "replace").lower()
    if response.status == 404:
        return "MODEL_NOT_FOUND"
    if "memory" in text:
        return "MODEL_MEMORY"
    return "MODEL_LOAD" if response.status == 500 else "PRELOAD_FAILED"


# 모델을 실제 대화 생성 없이 동일한 컨텍스트 크기로 미리 올리고 처음 쓰는 모델은 토큰 수를 측정한다.
def preload(path):
    from .providers import settings
    from .database import repository, db_engine
    from .core.context_manager import load_budget
    from . import model_limits
    from sqlalchemy.orm import Session

    with trace("preload", "ollama"):
        model, _ = settings("ollama", path)
        repository.ensure_ready(path)
        try:
            digest = model_limits.sync(path, model)
        except ProviderError:
            # 연결 오류는 바로 아래의 로딩 요청에서 사용자에게 알린다.
            digest = None
        with Session(db_engine(path)) as db:
            config = options(load_budget(db, "ollama", model))
        if config["keep_alive"] == 0:
            raise ValueError("즉시 해제 설정에서는 사전 로딩을 사용할 수 없습니다.")
        body = dict(model=model, stream=False, messages=[], **config)
        conn = HTTPConnection(*address(), timeout=240)
        try:
            conn.request("POST", "/api/chat", json.dumps(body).encode(),
                         {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ProviderError(load_error(response), "모델 로딩 실패", response.status)
                if json.load(response).get("done") is not True:
                    raise ProviderError("PRELOAD_FAILED", "모델 로딩 실패", response.status)
            model_limits.calibrate(path, model, digest, config)
            return {"model": model, "keep_alive": config["keep_alive"], "gpu": model_limits.gpu_share(model)}
        except ConnectionRefusedError as exc:
            raise ProviderError("STREAM_CONNECTION", "Ollama 연결 실패") from exc
        except TimeoutError as exc:
            raise ProviderError("STREAM_TIMEOUT", "모델 준비 시간 초과") from exc
        except (HTTPException, OSError, ValueError, AttributeError) as exc:
            raise ProviderError("PRELOAD_FAILED", "Ollama 사전 로딩 실패") from exc
        finally:
            conn.close()
