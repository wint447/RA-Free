from dataclasses import dataclass, replace
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..database import db_engine, repository
from ..database.models import Project, ModelSettings, AIModel, Provider, Summary
from ..database.repositories import memories, messages, settings
from ..memory import recall
from ..rag.search import attach, find
from ..tools.files import RANGE, named
from ..tools.registry import load as tool_settings
from .prompt_manager import compose
from .compressor import compress
from .token_manager import Budget, ContextOverflow, EXTERNAL_LIMITS


# 한 요청에 적용한 메시지와 사용량 통계, 저장할 요약을 묶는다.
@dataclass
class Context:
    messages: list
    budget: Budget
    stats: dict
    summary: tuple | None
    evidence: list

    @property
    def sources(self):
        """실시간 응답 형식은 유지하고 검증용 해시는 내부에서만 쓴다."""
        return [{k: v for k, v in item.items() if k != "sha256"} for item in self.evidence]


# 저장한 한도가 모델의 최대 길이를 넘지 않게 맞추고, 처음 사용하는 모델은 기본 예산을 쓴다.
def load_budget(db, provider, name):
    row = db.scalar(select(ModelSettings).join(AIModel, ModelSettings.model_id == AIModel.id)
                    .join(AIModel.provider).where(Provider.code == provider, AIModel.name == name))
    local = provider == "ollama"
    if row is None:
        return Budget(local=True) if local else Budget(*EXTERNAL_LIMITS)
    context, output = row.context_tokens, row.output_tokens
    if row.max_context and context > row.max_context:
        context = row.max_context
        output = min(output, max(1, context // 2))
    return Budget(context, output, local, row.token_scale if local else 1.0)


# 지침과 질문을 보존하고 프로젝트 파일, 기억, 최근 대화 쌍, 압축 기록을 예산 안에서 배치한다.
def build(path, scope, prompt, project_id=None, task=None, overhead=None, reading=False, standalone=False):
    repository.ensure_ready(path)
    local = scope[0] == "ollama"
    with Session(db_engine(path)) as db:
        project = db.get(Project, project_id) if project_id is not None else None
        if project_id is not None and project is None:
            raise LookupError("등록되지 않은 프로젝트입니다.")
        sid = memories.room_id(db, scope, project_id)
        system = compose(db, local, project, sid)
        full = budget = load_budget(db, *scope[:2])
        # 도구 설명과 결과가 들어갈 자리를 남기고 나머지 공간에 대화를 배치한다.
        extra = overhead(full) if overhead else 0
        budget = replace(full, context=full.context - extra)
        size = settings.history_turns(db)
        rows = messages.history(db, *scope, size + (8 if local else 0), 0, project_id)
        notes = recall(db, scope, project_id, prompt) if local else []
        old = db.get(Summary, sid) if local and sid else None

    question = dict(role="user", content=f"이번 작업 지침: {task}\n{prompt}" if task else prompt)
    history = []
    records = []

    # 기록과 대화가 추가될 때마다 실제 전송할 형태로 예산을 계산한다.
    def render():
        return [dict(role="system", content="\n".join([system, *records])), *history, question]

    if not budget.fits(render()):
        raise ContextOverflow("지침과 질문이 입력 예산을 초과했습니다. 내용을 줄이거나 나눠 주세요.")
    # 파일 조각은 남은 입력 공간의 60%까지만 사용하고 외부 제공자에는 전달하지 않는다.
    sources = []
    if local and project_id is not None and not standalone:
        room = (budget.context - budget.output - budget.estimate(render())) * 3 // 5
        # 파일과 줄을 지정한 질문은 비슷한 조각 대신 그 줄만 근거로 사용한다.
        enabled, disabled = tool_settings(path)
        found = []
        if enabled and RANGE.search(prompt):
            if "read_file" not in disabled:
                found = named(path, project_id, prompt, room, budget.count)
        elif enabled and "search_files" not in disabled:
            found = find(path, project_id, prompt, rows[-1]["prompt"] if rows else "")
        question["content"], sources = attach(found, question["content"], room, budget.count, reading)
    # 대화가 길면 요약을 넣을 공간을 먼저 확보한다.
    reserve = 0
    if local and rows:
        total = sum(budget.count(r["prompt"]) + budget.count(r["answer"]) + 24 for r in rows)
        free = budget.context - budget.output - budget.estimate(render())
        if len(rows) > size or total > free:
            reserve = min(540, free // 3)
    for note in notes:
        records.append("참고 기억: " + note)
        if (sum(len(r.encode()) for r in records) > 900 or
                budget.estimate(render()) + reserve + budget.output > budget.context):
            records.pop()
    count = len(records)
    for row in reversed(rows[-size:]):
        history[:0] = [dict(role="user", content=row["prompt"]),
                       dict(role="assistant", content=row["answer"])]
        if budget.estimate(render()) + reserve + budget.output > budget.context:
            del history[:2]
            break
    kept = len(history) // 2
    omitted = rows[:len(rows)-kept]
    update = None
    used = 0
    if local and omitted:
        last = omitted[-1]["id"]
        reuse = old and old.through_id <= last
        fresh = [r for r in omitted if not reuse or r["id"] > old.through_id]
        summary = compress(old.content if reuse else "", fresh)
        if fresh:
            update = (last, summary)
        for line in reversed(summary.splitlines()):
            records.append("이전 대화 발췌: " + line)
            if not budget.fits(render()):
                records.pop()
                break
            used += 1
    result = render()
    stats = dict(estimated_input=budget.estimate(result) + extra, output_budget=budget.output,
                 context_limit=full.context, history_pairs=kept,
                 memory_count=count, compressed=used, source_count=len(sources))
    return Context(result, full, stats, update, sources)
