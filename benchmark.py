"""로컬 모델의 일반·스트리밍 응답을 임시 DB에서 교차 측정한다."""
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from main import load_env
from ra_free import diagnostics
from ra_free.database import db_engine
from ra_free.engine import chat, stream_chat
from ra_free.ollama_config import options, preload

PROMPT = "Return only these words, in order: red blue green black white orange yellow purple."


# 테스트에서만 두 모드의 샘플링 조건을 동일하게 고정한다.
def fixed_options(budget):
    body = options(budget)
    body["options"].update(temperature=0, seed=42)
    return body


# 이전 대화가 없는 방에서 같은 입력을 보내고 완료 시점까지 측정한다.
def measure(path, mode, index):
    scope = ("ollama", f"bench-{index}", PROMPT, path)
    start = monotonic()
    if mode == "stream":
        parts = []
        for item in stream_chat(*scope):
            if item["type"] == "DELTA":
                parts.append(item["content"])
            if item["type"] == "ERROR":
                raise RuntimeError(item["code"])
        assert item["type"] == "COMPLETED"
        answer = "".join(parts)
    else:
        answer = chat(*scope)
    elapsed = round((monotonic()-start)*1000)
    with db_engine(path).connect() as db:
        row = db.exec_driver_sql("""SELECT first_token_ms, load_ms, prompt_eval_ms,
            generation_ms, input_tokens, output_tokens, tokens_per_second FROM generation_runs
            WHERE session=? AND status='COMPLETED'""", (scope[1],)).one()
    print(mode, elapsed, *row, flush=True)
    return elapsed, answer, row


# 준비 요청은 제외하고 실행 순서를 교대하며 각 방식의 중앙값을 계산한다.
def benchmark(path):
    print(preload(path), flush=True)
    print("mode total_ms first_ms load_ms prompt_ms gen_ms input output tok/s")
    measure(path, "warmup", 0)
    results = {"normal": [], "stream": []}
    for index, mode in enumerate(["normal","stream","stream","normal"]*2, 1):
        results[mode].append(measure(path, mode, index))
    for mode, values in results.items():
        print(mode, "median_ms", median(v[0] for v in values))
    print("stream median first_ms", median(v[2][0] for v in results["stream"]))
    print("identical output and token counts",
          len({(v[1], *v[2][4:6]) for group in results.values() for v in group}) == 1)


if __name__ == "__main__":
    load_env()
    with TemporaryDirectory() as folder, patch.object(diagnostics, "LOG_DIR", Path(folder)), \
            patch("ra_free.providers.options", fixed_options), patch("ra_free.ollama_stream.options", fixed_options):
        benchmark(Path(folder) / "benchmark.db")
