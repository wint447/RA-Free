"""Ollama에 설치된 모델을 조회하고 대화에 사용할 로컬 모델을 저장한다."""
from http.client import HTTPConnection, HTTPException
import json

from sqlalchemy.orm import Session

from .database import db_engine, repository
from .database.models import ModelSettings
from .database.repositories import models, settings as store
from .diagnostics import ProviderError
from .model_router import is_coder, recommend
from .ollama_endpoint import address
from .providers import LOCAL_MODEL, local_model


# 태그를 생략한 이름을 Ollama의 기본 태그와 맞춘다.
def full_name(name):
    name = name.strip()
    return name if not name or ":" in name.rpartition("/")[2] else name + ":latest"


# 화면에 필요한 정보만 남기고 대화에 쓸 수 없는 모델은 이유를 표시한다.
def describe(item):
    details = item.get("details") or {}
    abilities = item.get("capabilities")
    if abilities is None:
        # 기능 목록이 없는 이전 버전의 Ollama는 이름과 계열로 임베딩 모델을 구분한다.
        hint = f"{item['name']} {details.get('family')}".lower()
        abilities = [] if "embed" in hint or "bert" in hint else ["completion"]
    reason = None
    if item.get("remote_host") or item.get("remote_model"):
        reason = "외부 서버에서 실행되는 모델"
    elif "completion" not in abilities:
        reason = "대화용 모델이 아님"
    return dict(name=item["name"], size=item.get("size"), parameters=details.get("parameter_size"),
                quantization=details.get("quantization_level"), context_length=details.get("context_length"),
                digest=item.get("digest"), coder=is_coder(item["name"]), capabilities=abilities, selectable=reason is None, reason=reason)


# 모델을 메모리에 올리지 않고 설치 목록만 읽는다.
def installed():
    conn = HTTPConnection(*address(), timeout=5)
    try:
        conn.request("GET", "/api/tags")
        with conn.getresponse() as response:
            if response.status != 200:
                raise ProviderError("MODEL_HTTP", "Ollama 모델 목록 조회 실패", response.status)
            rows = [describe(item) for item in json.load(response)["models"]]
        return sorted(rows, key=lambda row: (not row["selectable"], row["name"]))
    except (OSError, HTTPException) as exc:
        raise ProviderError("MODEL_CONNECTION", "Ollama에 연결할 수 없습니다. 실행 상태를 확인하세요.") from exc
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ProviderError("MODEL_RESPONSE", "Ollama 모델 목록을 처리할 수 없습니다.") from exc
    finally:
        conn.close()


# 설치 목록에 현재 선택과 선택 출처(saved 또는 env)를 함께 표시한다.
def overview(path):
    rows = installed()
    name, source = local_model(path)
    for row in rows:
        row["selected"] = row["name"] == full_name(name)
    return dict(selected=name or None, source=source,
                available=any(row["selected"] and row["selectable"] for row in rows), models=rows)


# 질문에 더 알맞은 설치 모델을 찾는다. 추천은 참고용이므로 조회에 실패하면 생략한다.
def suggest(path, question):
    try:
        return recommend(installed(), full_name(local_model(path)[0]), question)
    except ProviderError:
        return None


# 대화 명령에 입력한 번호, 전체 이름, 하나로 좁혀지는 일부 이름을 모델 이름으로 바꾼다.
def pick(rows, text):
    text = text.strip()
    names = [row["name"] for row in rows if row["selectable"]]
    if text.isascii() and text.isdigit() and 1 <= int(text) <= len(names):
        return names[int(text) - 1]
    if any(row["name"] == full_name(text) for row in rows):
        return full_name(text)
    found = [name for name in names if text.lower() in name.lower()]
    if len(found) > 1:
        raise ValueError("여러 모델이 일치합니다: " + ", ".join(found))
    if not found:
        raise LookupError("일치하는 모델이 없습니다. /model로 설치 목록을 확인하세요.")
    return found[0]


# 설치된 로컬 대화 모델만 저장하고 토큰 한도를 조정할 수 있게 등록한다.
def select(path, name):
    name = full_name(name)
    row = next((item for item in installed() if item["name"] == name), None)
    if row is None:
        raise LookupError("설치되지 않은 모델입니다. 설치 목록을 확인하세요.")
    if not row["selectable"]:
        raise ValueError(f"선택할 수 없는 모델입니다: {row['reason']}")
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db, db.begin():
        model_id = models.resolve(db, "ollama", name)
        if db.get(ModelSettings, model_id) is None:
            db.add(ModelSettings(model_id=model_id))
            db.flush()
        db.get(ModelSettings, model_id).max_context = row["context_length"]
        store.put(db, LOCAL_MODEL, name)
    return name


# 저장한 선택을 지우고 .env의 OLLAMA_MODEL로 되돌린다.
def reset(path):
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db, db.begin():
        store.remove(db, LOCAL_MODEL)
    return local_model(path)[0]
