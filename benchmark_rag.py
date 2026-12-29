"""운영 색인을 읽기만 하고 로컬 Ollama에서 검색 방식별 상위 5개를 비교한다."""
import argparse
from statistics import median
from time import perf_counter

import httpx

from ra_free.database import DB, db_engine
from ra_free.rag.search import lookup
from ra_free.rag.embeddings import embed

CASES = [
    ("count_tokens", "ra_free/core/token_manager.py"),
    ("compressor.py", "ra_free/core/compressor.py"),
    ("safe_path", "ra_free/rag/scanner.py"),
    ("classify", "ra_free/diagnostics.py"),
    ("오래된 채팅을 짧게 줄이는 곳", "ra_free/core/compressor.py"),
    ("답변을 위해 남겨둘 공간 계산", "ra_free/core/token_manager.py"),
    ("비밀 설정 파일은 어디서 걸러내지", "ra_free/rag/scanner.py"),
    ("예외를 종류별로 나누는 부분", "ra_free/diagnostics.py"),
]


def evaluate(project, model):
    """동일한 원문 조각에 키워드, 벡터, 순위 합산 검색을 적용한다."""
    with db_engine(DB).connect() as db:
        db.exec_driver_sql("PRAGMA query_only=ON")
        rows = db.exec_driver_sql("""
            SELECT f.path,c.start_line,c.content FROM file_chunks c
            JOIN project_files f ON f.id=c.file_id WHERE f.project_id=? ORDER BY c.id
        """, (project,)).all()
        if not rows:
            raise ValueError("색인된 프로젝트를 선택하세요.")
        keys = [(r.path, r.start_line) for r in rows]
        keywords, times = [], []
        for question, _ in CASES:
            start = perf_counter()
            keywords.append([(r["path"], r["start_line"]) for r in lookup(db, project, question)])
            times.append(perf_counter() - start)
    print("chunks", len(rows), "keyword median ms", round(median(times)*1000, 2))
    with httpx.Client(base_url="http://127.0.0.1:11434", trust_env=False, timeout=120) as client:
        start = perf_counter()
        vectors = []
        for i in range(0, len(rows), 8):
            vectors.extend(embed(client, model, [r.path + "\n" + r.content for r in rows[i:i+8]]))
            if i % 80 == 0:
                print(len(vectors), "elapsed seconds", round(perf_counter()-start, 1), flush=True)
        print("index seconds", round(perf_counter()-start, 2), "dimensions", len(vectors[0]))
        totals, latency = [0, 0, 0], []
        for (question, expected), lexical in zip(CASES, keywords):
            start = perf_counter()
            prompt = "Instruct: Retrieve source code relevant to the question\nQuery: " + question
            query = embed(client, model, [prompt])[0]
            scores = [sum(a*b for a,b in zip(query, v, strict=True)) for v in vectors]
            dense = sorted(keys, key=dict(zip(keys, scores)).get, reverse=True)[:5]
            latency.append(perf_counter()-start)
            # Reciprocal rank fusion, 동점이면 기존 키워드 검색 순서를 유지한다.
            ranks = {}
            for results in (lexical, dense):
                for rank, key in enumerate(results, 1):
                    ranks[key] = ranks.get(key, 0) + 1/(60+rank)
            hybrid = sorted(ranks, key=ranks.get, reverse=True)[:5]
            hits = [int(any(p == expected for p, _ in group)) for group in (lexical, dense, hybrid)]
            print(question, hits)
            totals = [a+b for a,b in zip(totals, hits)]
        print("hits keyword/dense/hybrid", totals, "of", len(CASES))
        print("dense median ms", round(median(latency)*1000, 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", type=int, required=True)
    parser.add_argument("--model", default="qwen3-embedding:0.6b")
    args = parser.parse_args()
    evaluate(args.project_id, args.model)
