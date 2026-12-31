import json
from time import monotonic
from .database import DB, ROOT
from .database import repository
from .providers import complete, settings
from .core.context_manager import build
from .diagnostics import trace, request_scope
from contextlib import closing
from collections.abc import Iterator
from .core.cancellation import Cancellation, Cancelled
from .core.stream_events import StreamEvent
from .diagnostics import ProviderError, classify, event
from .ollama_stream import stream
from . import gemini_stream
from .pricing import cost, reservation
from .core.token_manager import Budget, ContextOverflow
from . import model_registry
from .tools.builtin import TOOLS
from .tools.files import RANGE
from .tools.runner import MAX_ROUNDS, Runner, Scope, parse
from .database.repositories.runs import Run

# 실시간 출력을 지원하는 제공자. 나머지 외부 제공자는 완성된 답변만 받는다.
STREAMING = ("ollama", "gemini")


# 일반 응답과 스트리밍에서 동일한 설정과 컨텍스트 검사를 사용한다.
def prepare(provider, session, prompt, db, project_id, task, overhead=None, reading=False, standalone=False):
    if not prompt.strip() or not session.strip():
        raise ValueError("세션 이름과 질문을 입력하세요.")
    model, _ = settings(provider, db)
    scope = (provider, model, session)
    return scope, build(db, scope, prompt, project_id, task, overhead, reading, standalone)


# 도구 설명이 차지할 토큰. 150은 모델 템플릿이 붙이는 안내문이다.
def tool_space(budget, definitions):
    return budget.count(json.dumps(definitions, ensure_ascii=False)) + 150 if definitions else 0


# 도구 설명과 결과가 들어갈 자리. 파일을 읽는 도구가 있으면 입력 공간의 4분의 1을 비워 둔다.
def tool_reserve(budget, tools, definitions):
    reading = any(tool.access == "read" for tool in tools)
    return tool_space(budget, definitions) + ((budget.context - budget.output) // 4 if reading else 200)


# 도구를 지원하는 로컬 모델에만 도구를 제공하고 확인할 수 없으면 일반 대화로 진행한다.
def available_tools(provider, model, db, project_id=None):
    if provider != "ollama":
        return []
    tools = TOOLS.active(db, project_id)
    if not tools:
        return []
    try:
        name = model_registry.full_name(model)
        return tools if any(row["name"] == name and "tools" in row["capabilities"]
                            for row in model_registry.installed()) else []
    except ProviderError:
        return []


# 도구를 쓰느라 여러 번 생성한 통계를 한 답변의 통계로 합친다.
def merge(total, usage):
    if total is None:
        return usage
    result = dict(usage)
    for key in ("output_tokens", "generation_ms", "prompt_eval_ms", "load_ms"):
        if total.get(key) is not None and usage.get(key) is not None:
            result[key] = total[key] + usage[key]
    if result.get("generation_ms") and result.get("output_tokens") is not None:
        result["tokens_per_second"] = round(result["output_tokens"] * 1000 / result["generation_ms"], 2)
    return result


# 외부로 보낼 요청의 최대 비용을 네트워크 없이 추정한다. 요금을 모르면 None이다.
def max_cost(scope, context):
    return cost(scope[0], scope[1], Budget(local=True).estimate(context.messages), context.budget.output)


# 외부 요청만 예산을 예약하며 로컬 요청은 제한하지 않는다.
def reserve(scope, context):
    return reservation(max_cost(scope, context)) if scope[0] != "ollama" else {}


# 최근 대화와 질문을 모델에 보내고 답변과 응답 시간을 저장한다.
def chat(provider, session, prompt, db=DB, *, project_id=None, task=None, sources=None,
         cancel=None, check=None, stats=None):
    started = monotonic()
    with request_scope() as rid:
        with trace("context", provider):
            scope, context = prepare(provider, session, prompt, db, project_id, task)
        # 외부 전송은 사용자가 승인한 내용과 같은지 호출자가 마지막으로 확인한다.
        if check:
            check(scope, context)
        if sources is not None:
            sources.extend(context.sources)
        run = Run(db, rid, scope, project_id, "normal", started, **reserve(scope, context))
        try:
            run.checkpoint()
            with trace("inference", provider):
                start = monotonic()
                answer = complete(provider, context.messages, model=scope[1], budget=context.budget, usage=run.stats,
                                  **({"cancel": cancel} if cancel else {}))
                elapsed = round((monotonic()-start)*1000)
            if stats is not None:
                stats.update(run.stats)
            if cancel and not cancel.finish():
                raise Cancelled
            with trace("storage", provider):
                repository.save(db, scope, prompt, answer, elapsed, project_id=project_id,
                                context=context, tokens=run.stats, run=run)
        except KeyboardInterrupt:
            run.abort("CANCELLED")
            raise
        except Exception as exc:
            # 취소로 연결을 끊어 생긴 통신 오류는 사용자 중단으로 처리한다.
            if cancel and not cancel.finish():
                run.abort("CANCELLED")
                raise Cancelled from None
            run.abort("FAILED", code=classify(exc))
            raise
        event("generation.completed", provider=provider, start=started, metrics=run.stats)
        return answer


# 모델 응답을 조각별로 전달하고 완료 신호가 확인된 대화만 저장한다. 외부 제공자는 승인 검사(check)가 필수다.
# 승인이 필요한 도구는 approve가 True를 반환할 때만 실행한다.
def stream_chat(provider, session, prompt, db=DB, *, project_id=None, task=None,
                cancel=None, check=None, approve=None, agent=None, standalone=False) -> Iterator[StreamEvent]:
    cancel = cancel or Cancellation()
    started = monotonic()
    with request_scope() as rid:
        event("stream.start", provider=provider)
    outcome = "CANCELLED"
    details = {}
    run = None
    pieces = []
    try:
        yield StreamEvent(type="START", request_id=rid)
        cancel.check()
        outside = provider != "ollama"
        if provider not in STREAMING:
            raise ProviderError("STREAM_UNSUPPORTED", "실시간 출력을 지원하지 않는 제공자입니다.")
        if outside and check is None:
            raise ProviderError("APPROVAL", "외부 전송 확인이 필요합니다.")
        tools = [] if outside else available_tools(provider, settings(provider, db)[0], db, project_id)
        if agent is not None:
            if outside:
                raise ValueError("Agent 작업은 로컬 모델만 사용합니다.")
            tools = [t for t in tools if t.name in agent.allowed]
        # 줄 지정 미리보기에는 원문이 자동 제공된다. 추가 탐색으로 모델이 빗나가지 않게 한다.
        preview = [tool for tool in tools if tool.name == "preview_edit"]
        if preview and RANGE.search(prompt) and any(word in prompt.lower() for word in ("preview_edit", "미리보기", "미리 보여", "diff")):
            tools = preview
        definitions = [tool.definition() for tool in tools]
        try:
            scope, context = prepare(provider, session, prompt, db, project_id, task,
                                     (lambda budget: tool_reserve(budget, tools, definitions)) if tools else None,
                                     any(tool.name == "read_file" for tool in tools), standalone)
        except ContextOverflow:
            if not tools:
                raise
            # 도구 설명 때문에 질문이 들어가지 않으면 도구 없이 답한다.
            tools = definitions = []
            scope, context = prepare(provider, session, prompt, db, project_id, task)
        if agent is not None and scope[1] != agent.task.model:
            raise ValueError("작업 도중 모델이 변경되었습니다.")
        if check:
            check(scope, context)
        run = Run(db, rid, scope, project_id, "agent" if agent is not None else "stream", started, **reserve(scope, context))
        cancel.check()
        # 참고한 파일이 있을 때만 출처를 덧붙여 기존 소비자와 호환한다.
        yield StreamEvent(type="CONTEXT_READY", request_id=rid, model=scope[1],
                          **({"sources": context.sources} if context.sources else {}))
        cancel.check()
        run.checkpoint()
        usage = None
        inference = monotonic()
        checkpoint = inference
        # 명시한 단일 파일·줄 범위는 모델이 임의로 확대하지 못하게 한다.
        ranges = RANGE.findall(prompt) if preview else []
        edit_range = None
        if len(ranges) > 1:
            # 서로 다른 범위를 한 번의 변경안으로 해석하지 않는다.
            tools = [tool for tool in tools if tool.name != "preview_edit"]
            definitions = [tool.definition() for tool in tools]
        if len(ranges) == 1:
            target, start, end = ranges[0]
            edit_range = (target, int(start), int(end or start))
        if agent is not None:
            edit_range = agent.range
        runner = Runner(tools, Scope(db, rid, project_id, count=context.budget.count,
                                     edit_range=edit_range), cancel, approve)
        messages = list(context.messages)

        # 모델이 도구를 요청하는 동안 결과를 붙여 다시 묻고, 마지막 차례에는 도구 없이 답하게 한다.
        def generate():
            if outside:
                yield from gemini_stream.stream(scope[1], context, cancel)
                return
            for turn in range(MAX_ROUNDS):
                offered = definitions if turn < MAX_ROUNDS - 1 else []
                raw, text = [], []
                if agent is not None:
                    agent.consume("inferences")
                with closing(stream(scope[1], context, cancel, messages, offered)) as chunks:
                    for kind, data in chunks:
                        if kind == "TOOL_CALLS":
                            raw.extend(data["calls"] if isinstance(data["calls"], list) else [None])
                            continue
                        if kind == "DELTA":
                            text.append(data["content"])
                        yield kind, data
                # 도구를 제공하지 않았는데 온 요청은 실행하지 않는다.
                if not raw or not offered:
                    return
                calls = parse(raw)
                messages.append(dict(role="assistant", content="".join(text), tool_calls=[
                    dict(function=dict(name=call.name, arguments=call.arguments)) for call in calls]))
                for call in calls:
                    budget = context.budget
                    room = (budget.context - budget.output - budget.estimate(messages)
                            - tool_space(budget, definitions) - 12)
                    known = len(context.evidence)
                    if agent is not None:
                        agent.consume("tool_calls")
                    with request_scope(rid):
                        report, result = runner.run(call, room, context.evidence)
                    content = json.dumps(result, ensure_ascii=False)
                    if budget.count(content) > room:
                        # 모델에 보여주지 못한 파일은 출처로도 남기지 않는다.
                        del context.evidence[known:]
                        report.update(status="error", detail="남은 입력 공간이 부족해 결과를 사용하지 못했습니다.")
                        content = '{"ok": false, "error": "결과를 넣을 공간이 부족합니다."}'
                    messages.append(dict(role="tool", tool_name=call.name, content=content))
                    # 새로 읽은 파일이 있으면 번호가 이어지는 전체 출처 목록을 함께 보낸다.
                    if len(context.evidence) > known:
                        report["sources"] = context.sources
                    yield "TOOL", report
                # 실제 입력과 비교하는 추정치도 도구 결과를 포함해 다시 계산한다.
                context.stats["estimated_input"] = (context.budget.estimate(messages)
                                                    + tool_space(context.budget, definitions))

        with closing(generate()) as chunks:
            for kind, data in chunks:
                cancel.check()
                if kind == "TOOL":
                    yield StreamEvent(type="TOOL", request_id=rid, **data)
                    cancel.check()
                    continue
                if kind == "DELTA":
                    if not pieces:
                        first = round((monotonic()-started)*1000)
                        run.stats["first_token_ms"] = first
                        with request_scope(rid):
                            event("stream.first_token", provider=provider, metrics=run.stats)
                        yield StreamEvent(type="FIRST_TOKEN", request_id=rid, elapsed_ms=first)
                        cancel.check()
                    pieces.append(data["content"])
                    yield StreamEvent(type="DELTA", request_id=rid, content=data["content"])
                    if len(pieces) == 1 or monotonic() - checkpoint >= 2:
                        run.checkpoint(None if agent is not None else "".join(pieces))
                        checkpoint = monotonic()
                else:
                    usage = merge(usage, data)
                    run.stats.update(usage)
                cancel.check()
        elapsed = round((monotonic()-inference)*1000)
        answer = "".join(pieces)
        if usage is None or not answer.strip():
            raise ProviderError("STREAM_INVALID_RESPONSE", "완성된 답변이 없습니다.")
        yield StreamEvent(type="USAGE", request_id=rid, **usage, **(
            {"cost": cost(provider, scope[1], usage["input_tokens"], usage["output_tokens"])} if outside else {}))
        if agent is not None:
            cancel.check()
            # 탐색 근거의 해시는 같은 작업 안에서만 대조한다.
            if getattr(agent,"read_evidence",None) is not None:
                agent.read_evidence=list(context.evidence)
            run.finish("COMPLETED")
        else:
            if not cancel.finish():
                raise Cancelled
            tokens = {key: usage[key] for key in ("input_tokens", "output_tokens")}
            question_id = repository.save(db, scope, prompt, answer, elapsed, project_id=project_id,
                                          context=context, tokens=tokens, run=run)
            if question_id is not None:
                details["question_id"] = question_id
        outcome = "COMPLETED"
        details["finish_reason"] = usage["finish_reason"]
    except Cancelled:
        pass
    except Exception as exc:
        if agent is not None or cancel.finish():
            with request_scope(rid):
                event("stream.failed", exc=exc, provider=provider, start=started)
            outcome = "ERROR"
            details["code"] = classify(exc)
    finally:
        if outcome == "CANCELLED":
            cancel.cancel()
        with request_scope(rid):
            if run and outcome != "COMPLETED":
                run.abort("FAILED" if outcome == "ERROR" else "CANCELLED",
                          None if agent is not None else "".join(pieces), details.get("code"))
            if outcome != "ERROR":
                event("stream." + outcome.lower(), provider=provider, start=started,
                      metrics=run.stats if run else None)
    yield StreamEvent(type=outcome, request_id=rid,
                      duration_ms=round((monotonic()-started)*1000), **details)
