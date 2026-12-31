"""SQLite 키워드 검색과 로컬 Qwen3 벡터 검색을 결합한다."""
import math
from heapq import nlargest

import httpx

from ..database import db_engine
from ..database.repositories import embeddings as cache
from ..diagnostics import event
from ..ollama_endpoint import url
from .embeddings import MODEL, embed, model_digest
from .search import LIMIT, PER_FILE, lookup
from .terms import query_words

DIMENSIONS = 1024
# Qwen3 0.6B의 프로젝트 소스 검색에 적용하는 초기 기준값이다.
MIN_SIMILARITY = 0.50


def query_vector(question, versions):
    """저장된 모델과 로컬 모델이 일치할 때만 질문 한 건을 변환한다."""
    with httpx.Client(base_url=url(), trust_env=False,
                      timeout=httpx.Timeout(5, connect=0.6)) as client:
        digest = model_digest(client, MODEL)
        if digest not in versions:
            return None
        prompt = "Instruct: Retrieve source code relevant to the question\nQuery: " + question
        vector = embed(client, MODEL, [prompt])[0]
        norm = math.hypot(*vector)
        if len(vector) != DIMENSIONS or not math.isfinite(norm) or not norm:
            raise ValueError("질문 벡터 오류")
        if model_digest(client, MODEL) != digest:
            return None
        return digest, [x / norm for x in vector]


def semantic(db, project, digest, query, limit):
    """코사인 유사도를 계산하며 상위 후보만 메모리에 남긴다."""
    def scored():
        for row, vector in cache.candidates(db, project, (MODEL, digest, DIMENSIONS)):
            norm = math.hypot(*vector)
            if norm and math.isfinite(norm):
                score = math.sumprod(query, vector) / norm
                if score >= MIN_SIMILARITY:
                    yield dict(path=row.path, sha256=row.sha256, start_line=row.start_line, end_line=row.end_line,
                               content=row.content, score=score)
    return nlargest(limit * 4, scored(), key=lambda row: row["score"])


def fuse(lexical, dense, limit=LIMIT):
    """RRF로 조각의 순위를 합산한다. 동점이면 키워드 순서를 우선한다."""
    scores, rows = {}, {}
    for source, results in (("keyword", lexical), ("vector", dense)):
        for rank, row in enumerate(results, 1):
            key = row["path"], row["start_line"], row["end_line"]
            item = rows.setdefault(key, dict(row, sources=[]))
            item["sources"].append(source)
            scores[key] = scores.get(key, 0) + 1 / (60 + rank)
    hits, counts = [], {}
    for key in sorted(scores, key=scores.get, reverse=True):
        path = key[0]
        if counts.get(path, 0) >= PER_FILE:
            continue
        counts[path] = counts.get(path, 0) + 1
        hits.append(dict(rows[key], score=scores[key]))
        if len(hits) == limit:
            break
    return hits


def search(path, project, question, *, mode="hybrid", limit=LIMIT):
    """현재 색인만 검색한다. 벡터가 없거나 Ollama가 실패하면 키워드로 복귀한다."""
    engine = db_engine(path)
    query = None
    if mode == "hybrid" and query_words(question):
        with engine.connect() as db:
            versions = cache.versions(db, project, MODEL, DIMENSIONS)
        if versions:
            try:
                query = query_vector(question, versions)
            except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
                event("rag.vector_unavailable", exc=exc)
    # 추론을 마친 뒤 동일한 SQLite 스냅샷에서 두 순위를 읽는다.
    with engine.connect() as db:
        if db.dialect.name == "sqlite":
            db.exec_driver_sql("BEGIN")
        lexical = lookup(db, project, question, limit)
        dense = semantic(db, project, *query, limit) if query else []
    return fuse(lexical, dense, limit)
