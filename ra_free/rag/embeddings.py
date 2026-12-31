"""로컬 Ollama 벡터를 8개씩 저장한다. 중단 후 같은 명령으로 재개할 수 있다."""
import argparse
import math
import struct

import httpx

from ..database import DB
from ..database.repositories import embeddings as cache
from ..ollama_endpoint import url
from .index import refresh

MODEL = "qwen3-embedding:0.6b"


def embed(client, model, texts):
    """CPU에서 정규화된 벡터를 요청하고 입력 잘림을 금지한다."""
    response = client.post("/api/embed", json=dict(
        model=model, input=texts, truncate=False, options=dict(num_gpu=0, num_ctx=2048),
        keep_alive="2m"))
    response.raise_for_status()
    vectors = response.json()["embeddings"]
    if len(vectors) != len(texts) or not all(vectors):
        raise ValueError("임베딩 결과 수 또는 차원 오류")
    return vectors


def model_digest(client, model):
    """태그가 같아도 설치된 가중치가 바뀌면 별도 버전으로 처리한다."""
    response = client.get("/api/tags")
    response.raise_for_status()
    for item in response.json()["models"]:
        if item["name"] == model and item.get("digest"):
            return item["digest"]
    raise ValueError("설치된 로컬 모델을 찾을 수 없습니다.")


def encode(vector, dimensions):
    """유효한 벡터만 little-endian Float32로 변환한다."""
    if (len(vector) != dimensions or not all(math.isfinite(x) for x in vector)
            or not any(vector)):
        raise ValueError("임베딩 차원 또는 값 오류")
    return struct.pack(f"<{dimensions}f", *vector)


def build(path, project, client, model=MODEL, dimensions=1024, progress=None, *, only=None):
    """미생성 또는 버전이 다른 조각만 처리한다. 추론 중 DB 잠금을 잡지 않는다."""
    spec = (model, model_digest(client, model), dimensions)
    pending = list(cache.inputs(path, project, spec, only=only))
    for offset in range(0, len(pending), 8):
        batch = pending[offset:offset+8]
        vectors = embed(client, model, [item[1] for item in batch])
        blobs = [encode(v, dimensions) for v in vectors]
        if model_digest(client, model) != spec[1]:
            raise RuntimeError("생성 중 모델 버전이 변경되었습니다.")
        cache.save_batch(path, project, spec, batch, blobs)
        if progress:
            progress(offset + len(batch), len(pending))
    return len(pending)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", type=int, required=True)
    args = parser.parse_args()
    result = refresh(DB, args.project_id)
    print(result, flush=True)
    if result["truncated"] or result["failures"]:
        raise SystemExit("불완전한 색인입니다. 제외 및 실패 내역을 확인하세요.")
    with httpx.Client(base_url=url(), trust_env=False, timeout=120) as local:
        count = build(DB, args.project_id, local, progress=lambda n, total: print(n, "/", total, flush=True))
        print("저장한 벡터", count)
