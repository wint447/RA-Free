"""로컬 모델의 토큰 한도를 관리하고 실제 토큰 수로 추정값을 보정한다."""
from http.client import HTTPConnection, HTTPException
import json

from sqlalchemy.orm import Session

from .core.token_manager import count_tokens
from .database import db_engine, repository
from .database.models import AIModel, ModelSettings
from .database.repositories import models
from .diagnostics import ProviderError, event
from .model_registry import full_name, installed
from .ollama_endpoint import address
from .providers import settings

DEFAULT = dict(context_tokens=4096, output_tokens=1024)
# 문장 종류에 따른 차이와 짧은 표본의 오차를 고려한 여유분이다.
MARGIN = 1.2
SCALE = 0.8, 4.0
# 한글, 영문, 코드, 표에서 실제 토큰 수를 비교하는 고정 문장이며 사용자 자료는 쓰지 않는다.
SAMPLES = (
    "대화방을 새로 만들면 이전 대화는 그대로 보관되며, 필요할 때 목록에서 다시 열 수 있습니다. 질문이 길어지면 "
    "중요한 내용을 먼저 적고 나머지는 나누어 보내는 편이 좋습니다. 저장된 자료는 외부로 전송하지 않습니다.\n",
    "The server keeps every finished answer and restores the conversation when the window opens again. "
    "Long questions should be split into smaller parts so that the important details are not removed.\n",
    'def load_items(path, limit=20):\n    rows = []\n    for line in open(path, encoding="utf8"):\n'
    '        name, _, value = line.partition("=")\n        if name.strip() and not line.startswith("#"):\n'
    '            rows.append({"name": name.strip(), "value": value.strip()})\n    return rows[:limit]\n',
    "| 항목 | 값 | 비고 |\n|---|---:|---|\n| 2026-12-29 | 12,345.67 | R:\\project\\demo\\app.py:120 |\n"
    "| GET /api/v1/users?id=42 | 404 | NOT_FOUND |\n",
)


# Ollama에 JSON 요청 하나를 보내고 정상 응답만 반환한다.
def request(method, path, body=None):
    conn = HTTPConnection(*address(), timeout=60)
    try:
        conn.request(method, path, json.dumps(body).encode() if body else None,
                     {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ProviderError("MODEL_HTTP", "Ollama 요청 실패", response.status)
            data = json.load(response)
            if not isinstance(data, dict):
                raise ValueError
            return data
    except (OSError, HTTPException) as exc:
        raise ProviderError("MODEL_CONNECTION", "Ollama에 연결할 수 없습니다. 실행 상태를 확인하세요.") from exc
    except ValueError as exc:
        raise ProviderError("MODEL_RESPONSE", "Ollama 응답을 처리할 수 없습니다.") from exc
    finally:
        conn.close()


# 표본마다 실제 토큰 수를 추정값과 비교해 가장 불리한 비율로 보정값을 정한다.
def measure(model, config):
    ratios = []
    for sample in SAMPLES:
        body = dict(config, model=model, prompt=sample, raw=True, stream=False,
                    options=dict(config["options"], num_predict=1))
        actual = request("POST", "/api/generate", body).get("prompt_eval_count")
        if type(actual) is not int or actual < 1:
            raise ProviderError("MODEL_RESPONSE", "토큰 수를 확인할 수 없습니다.")
        ratios.append(actual / count_tokens(sample))
    return round(min(SCALE[1], max(SCALE[0], max(ratios) * MARGIN)), 3)


# 모델이 등록되지 않았으면 기본 한도로 추가한다.
def row_of(db, name):
    model_id = models.resolve(db, "ollama", name)
    row = db.get(ModelSettings, model_id)
    if row is None:
        row = ModelSettings(model_id=model_id, token_scale=1.0, **DEFAULT)
        db.add(row)
    return row


# 설치된 모델의 최대 길이를 저장하고 측정이 필요한 가중치 버전을 반환한다.
def sync(path, name):
    info = next((item for item in installed() if item["name"] == full_name(name)), None)
    if info is None:
        return None
    with Session(db_engine(path)) as db, db.begin():
        row = row_of(db, name)
        row.max_context = info["context_length"]
        return info["digest"] if info["digest"] != row.digest else None


# 모델을 불러온 뒤 한 번만 측정한다. 실패해도 기존 추정값으로 대화를 계속한다.
def calibrate(path, name, digest, config):
    if not digest:
        return
    try:
        scale = measure(name, config)
        with Session(db_engine(path)) as db, db.begin():
            row = row_of(db, name)
            row.token_scale, row.digest = scale, digest
    except ProviderError as exc:
        event("model.calibration_failed", exc=exc)


# 메모리에 올라간 모델 중 GPU에 배치된 비율을 백분율로 반환한다.
def gpu_share(name):
    try:
        for item in request("GET", "/api/ps").get("models") or []:
            if item.get("name") == full_name(name) and item.get("size"):
                return round(100 * item.get("size_vram", 0) / item["size"])
    except (ProviderError, TypeError, AttributeError):
        pass
    return None


# 현재 모델에 적용되는 한도, 보정 상태와 메모리 배치를 조회한다.
def overview(path):
    repository.ensure_ready(path)
    name, _ = settings("ollama", path)
    sync(path, name)
    with Session(db_engine(path)) as db:
        from .core.context_manager import load_budget
        row, budget = row_of(db, name), load_budget(db, "ollama", name)
        return dict(model=name, context=budget.context, output=budget.output, max_context=row.max_context,
                    scale=budget.scale, measured=row.digest is not None, gpu=gpu_share(name))


# 등록된 모델의 한도를 저장한다. 생략한 값은 유지하고 모델이 지원하는 범위만 허용한다.
def change(path, model_id, context=None, output=None):
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db, db.begin():
        if not db.get(AIModel, model_id):
            raise LookupError("등록되지 않은 모델입니다.")
        row = db.get(ModelSettings, model_id)
        if row is None:
            row = ModelSettings(model_id=model_id, token_scale=1.0, **DEFAULT)
            db.add(row)
        context = row.context_tokens if context is None else context
        output = row.output_tokens if output is None else output
        if not 512 <= context <= 262144:
            raise ValueError("전체 한도는 512~262144 토큰으로 입력하세요.")
        if row.max_context and context > row.max_context:
            raise ValueError(f"이 모델은 최대 {row.max_context:,}토큰까지 지원합니다.")
        if output < 1 or context < output + 256:
            raise ValueError("답변 한도를 뺀 입력 공간이 256토큰 이상이어야 합니다.")
        row.context_tokens, row.output_tokens = context, output


# 현재 모델의 한도를 바꾸거나 모델이 허용하는 기본값으로 되돌린다.
def change_current(path, context=None, output=None, reset=False):
    repository.ensure_ready(path)
    name, _ = settings("ollama", path)
    sync(path, name)
    with Session(db_engine(path)) as db, db.begin():
        row = row_of(db, name)
        db.flush()
        model_id, limit = row.model_id, row.max_context
    if reset:
        context = min(DEFAULT["context_tokens"], limit or DEFAULT["context_tokens"])
        output = min(DEFAULT["output_tokens"], context // 2)
    change(path, model_id, context, output)
