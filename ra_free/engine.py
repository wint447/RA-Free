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
from .database.repositories.runs import Run


# 일반 응답과 스트리밍에서 동일한 설정과 컨텍스트 검사를 사용한다.
def prepare(provider, session, prompt, db, project_id, task):
    if not prompt.strip() or not session.strip():
        raise ValueError("세션 이름과 질문을 입력하세요.")
    model, _ = settings(provider)
    scope = (provider, model, session)
    return scope, build(db, scope, prompt, project_id, task)


# 최근 대화와 질문을 모델에 보내고 답변과 응답 시간을 저장한다.
def chat(provider, session, prompt, db=DB, *, project_id=None, task=None, sources=None):
    started = monotonic()
    with request_scope() as rid:
        with trace("context", provider):
            scope, context = prepare(provider, session, prompt, db, project_id, task)
        if sources is not None:
            sources.extend(context.sources)
        run = Run(db, rid, scope, project_id, "normal", started)
        try:
            run.checkpoint()
            with trace("inference", provider):
                start = monotonic()
                answer = complete(provider, context.messages, budget=context.budget, usage=run.stats)
                elapsed = round((monotonic()-start)*1000)
            with trace("storage", provider):
                repository.save(db, scope, prompt, answer, elapsed, project_id=project_id,
                                context=context, tokens=run.stats, run=run)
        except KeyboardInterrupt:
            run.abort("CANCELLED")
            raise
        except Exception as exc:
            run.abort("FAILED", code=classify(exc))
            raise
        event("generation.completed", provider=provider, start=started, metrics=run.stats)
        return answer


# 모델 응답을 조각별로 전달하고 완료 신호가 확인된 대화만 저장한다.
def stream_chat(provider, session, prompt, db=DB, *, project_id=None, task=None,
                cancel=None) -> Iterator[StreamEvent]:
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
        if provider != "ollama":
            raise ProviderError("STREAM_UNSUPPORTED", "현재 Ollama 스트리밍만 지원합니다.")
        scope, context = prepare(provider, session, prompt, db, project_id, task)
        run = Run(db, rid, scope, project_id, "stream", started)
        cancel.check()
        # 참고한 파일이 있을 때만 출처를 덧붙여 기존 소비자와 호환한다.
        yield StreamEvent(type="CONTEXT_READY", request_id=rid,
                          **({"sources": context.sources} if context.sources else {}))
        cancel.check()
        run.checkpoint()
        usage = None
        inference = monotonic()
        checkpoint = inference
        with closing(stream(scope[1], context, cancel)) as chunks:
            for kind, data in chunks:
                cancel.check()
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
                        run.checkpoint("".join(pieces))
                        checkpoint = monotonic()
                else:
                    usage = data
                    run.stats.update(data)
                cancel.check()
        elapsed = round((monotonic()-inference)*1000)
        answer = "".join(pieces)
        if usage is None or not answer.strip():
            raise ProviderError("STREAM_INVALID_RESPONSE", "완성된 답변이 없습니다.")
        yield StreamEvent(type="USAGE", request_id=rid, **usage)
        if not cancel.finish():
            raise Cancelled
        tokens = {key: usage[key] for key in ("input_tokens", "output_tokens")}
        repository.save(db, scope, prompt, answer, elapsed, project_id=project_id,
                        context=context, tokens=tokens, run=run)
        outcome = "COMPLETED"
        details["finish_reason"] = usage["finish_reason"]
    except Cancelled:
        pass
    except Exception as exc:
        if cancel.finish():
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
                          "".join(pieces), details.get("code"))
            if outcome != "ERROR":
                event("stream." + outcome.lower(), provider=provider, start=started,
                      metrics=run.stats if run else None)
    yield StreamEvent(type=outcome, request_id=rid,
                      duration_ms=round((monotonic()-started)*1000), **details)
