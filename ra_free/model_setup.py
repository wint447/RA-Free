"""대화 모델이 없을 때 필요한 준비를 판단하고, 동의한 추천 모델만 Ollama로 내려받는다."""
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json

from . import environment, model_registry as registry
from .diagnostics import ProviderError
from .ollama_endpoint import address, command, mode
from .ollama_stream import StreamSocket
from .providers import local_model
from .rag.embeddings import MODEL as VECTOR_MODEL

# 이 프로젝트에서 실제로 검증한 모델만 추천한다. 크기는 내려받기 전에 안내할 근삿값이다.
CATALOG = (dict(name="qwen3:4b-instruct", size=2_497_293_803, license="Apache 2.0",
                note="한국어 대화와 파일 도구를 확인한 기본 모델"),)


# 검색용 모델은 설정에서만 제안하며 대화 모델로 선택하지 않는다.
SEARCH = dict(name=VECTOR_MODEL, size=639_000_000, license="Apache 2.0",
              note="문서 의미 검색용 · 설치 후 아래 프로젝트 의미 검색에서 벡터 갱신을 누르세요.")


# Ollama에 연결할 수 없을 때 내장 엔진 문제인지, 설치가 필요한지, 실행만 하면 되는지 구분한다.
def offline():
    state = "engine" if mode() in ("own", "failed") else "stopped" if command() else "missing"
    return dict(state=state, model=None, choices=[], offers=list(CATALOG))


# 설치 목록과 현재 선택으로 다음에 할 일을 정한다.
def describe(rows, name):
    names = [row["name"] for row in rows if row["selectable"]]
    ready = bool(name) and registry.full_name(name) in names
    return dict(state="ready" if ready else "choose" if names else "download",
                model=registry.full_name(name) if ready else None,
                choices=[dict(name=row["name"], size=row.get("size")) for row in rows if row["selectable"]],
                offers=[item for item in CATALOG if item["name"] not in names])


# 선택한 적이 없으면 기본 모델이나 하나뿐인 모델을 저장한다. 사용자가 고른 이름은 바꾸지 않는다.
def prepare(path):
    name = local_model(path)[0]
    data = describe(registry.installed(), name)
    if data["state"] == "choose" and not name:
        names = [item["name"] for item in data["choices"]]
        # 이미 설치된 기본 모델이 있으면 고르게 하지 않고 바로 쓴다.
        ready = next((item["name"] for item in CATALOG if item["name"] in names), names[0] if len(names) == 1 else None)
        if ready:
            return dict(data, state="selected", model=registry.select(path, ready))
    if data["state"] == "download" and data["offers"]:
        # 새로 받아야 할 때만 PC 사양과 인터넷 연결을 확인한다.
        data["plan"] = environment.plan(data["offers"][0]["name"], data["offers"][0]["size"])
    return data


# 내려받기 진행 상황을 한 행씩 읽는다. 오류 원문에는 경로가 있을 수 있어 전달하지 않는다.
def progress(response):
    layers = {}
    while line := response.readline(1048577):
        if not line.strip():
            continue
        data = json.loads(line)
        if "error" in data:
            raise ProviderError("MODEL_PULL", "모델 내려받기 실패")
        if data.get("status") == "success":
            yield None
            return
        if data.get("digest") and type(data.get("total")) is int:
            layers[data["digest"]] = data.get("completed") or 0, data["total"]
        yield sum(done for done, _ in layers.values()), sum(total for _, total in layers.values())
    raise ProviderError("MODEL_PULL", "완료 신호 전에 연결 종료")


# 모델 폴더의 남은 용량을 확인한다. 이미 받은 조각은 자리를 차지하고 있으므로 필요한 용량에서 뺀다.
def check_space(name, size):
    try:
        need, _, _ = environment.download_size(name, size)
        folder = environment.model_folder()
        free = environment.free_space(folder)
    except (OSError, RuntimeError):
        # 위치를 알 수 없으면 막지 않는다. 공간이 부족하면 Ollama가 오류를 돌려준다.
        return
    if free < need:
        raise ValueError(f"디스크 공간이 부족합니다. {need / 1e9:.1f} GB가 필요하지만 {folder.anchor}에 {free / 1e9:.1f} GB만 남았습니다.")


# 추천 목록에 있는 모델만 내려받는다. 중지한 부분은 Ollama가 보관해 다음에 이어받는다.
def pull(path, name, report, cancel):
    item = next((item for item in (*CATALOG, SEARCH) if item["name"] == name), None)
    if item is None:
        raise ValueError("추천 목록에 있는 모델만 받을 수 있습니다.")
    cancel.check()
    check_space(name, item["size"])
    conn = HTTPConnection(*address(), timeout=5)
    last = None
    with closing(conn):
        try:
            cancel.check()
            conn.sock = StreamSocket()
            conn.sock.cancel = cancel
            conn.sock.settimeout(5)
            conn.sock.connect(address())
            with cancel.attached(conn.sock):
                conn.request("POST", "/api/pull", json.dumps(dict(model=name, stream=True)).encode(),
                             {"Content-Type": "application/json"})
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise ProviderError("MODEL_PULL", "모델 내려받기 실패", response.status)
                    for step in progress(response):
                        if step is None:
                            break
                        # 조각 정보가 늦게 도착해도 진행률이 뒤로 가지 않도록 안내한 크기를 함께 쓴다.
                        total = max(step[1], item["size"])
                        percent = step[0] * 100 // total
                        if percent != last:
                            last = percent
                            report(step[0], total)
        except (OSError, HTTPException, ValueError, AttributeError) as exc:
            cancel.check()
            raise ProviderError("MODEL_PULL", "모델 내려받기 실패") from exc
    # 이미 쓰는 모델이 있으면 선택을 바꾸지 않는다.
    current = local_model(path)[0]
    if name == VECTOR_MODEL:
        if not any(row["name"] == name for row in registry.installed()):
            raise ProviderError("MODEL_PULL", "검색용 모델의 설치를 확인하지 못했습니다.")
        return current
    if describe(registry.installed(), current)["state"] == "ready":
        return registry.full_name(current)
    return registry.select(path, name)
