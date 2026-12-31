from typing import Literal, TypedDict


# CLI와 이후 화면에서 공유하는 JSON 호환 스트리밍 이벤트.
class StreamEvent(TypedDict, total=False):
    type: Literal["START", "CONTEXT_READY", "MODEL_LOADING", "FIRST_TOKEN", "TOOL",
                  "DELTA", "USAGE", "COMPLETED", "CANCELLED", "ERROR"]
    request_id: str
    question_id: int
    model: str
    content: str
    elapsed_ms: int
    duration_ms: int
    input_tokens: int | None
    output_tokens: int | None
    generation_ms: int | None
    prompt_eval_ms: int | None
    prompt_tokens_per_second: float | None
    load_ms: int | None
    tokens_per_second: float | None
    finish_reason: str
    cost: float | None
    sources: list[dict]
    code: str
    name: str
    label: str
    status: str
    detail: str
    diff: str
    preview_id: int
    proposal: str
