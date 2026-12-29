"""동기 스트리밍 엔진을 FastAPI의 SSE 응답으로 연결한다."""
import asyncio
from contextlib import closing
import json
from threading import Lock, Thread

from fastapi.responses import StreamingResponse

from .core.cancellation import Cancellation, Cancelled
from .diagnostics import classify, event, request_scope
from .engine import stream_chat

TERMINAL = ("COMPLETED", "CANCELLED", "ERROR")


# 이벤트 하나를 UTF-8 JSON 한 줄로 이루어진 SSE 프레임으로 변환한다.
def frame(item):
    return f"data: {json.dumps(item, ensure_ascii=False)}\n\n".encode("utf-8", "replace")


# 정상 종료와 연결 끊김을 구분하지 않고 응답이 끝나면 취소 토큰을 정리한다.
class EventResponse(StreamingResponse):
    media_type = "text/event-stream"

    # 캐시와 프록시 버퍼링을 막는 헤더를 적용한다.
    def __init__(self, source, close=lambda: None, status_code=200):
        super().__init__(source, status_code, headers={"Cache-Control": "no-cache, no-store",
                                          "X-Accel-Buffering": "no"})
        self.close = close

    # 본문 전송 전후 어느 시점에 연결이 끊겨도 생성 중단을 요청한다.
    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.close()


# 현재 서버 프로세스에서 진행 중인 스트리밍 요청과 취소 토큰을 관리한다.
class StreamHub:
    # 요청 ID별 토큰 저장소를 준비한다.
    def __init__(self, db):
        self.db = db
        self.tokens = {}
        self.lock = Lock()

    # 취소 결과를 접수, 저장·종료 처리 중, 알 수 없는 요청으로 구분한다.
    def cancel(self, rid):
        with self.lock:
            token = self.tokens.get(rid)
        if token is None:
            return "unknown"
        if token.cancel():
            return "accepted"
        try:
            token.check()
        except Cancelled:
            return "accepted"
        return "late"

    # 전용 스레드에서 생성기를 실행하고 이벤트를 전달할 응답을 만든다.
    def open(self, rid, body, release, check=None):
        token = Cancellation()
        # 출력 토큰 한도가 있으므로 제한 없는 큐로 생산자의 영구 대기를 막는다.
        queue = asyncio.Queue()
        with self.lock:
            self.tokens[rid] = token
        worker = Thread(target=self.produce, name="stream-" + rid, daemon=True,
                        args=(rid, body, token, asyncio.get_running_loop(), queue, release, check))
        try:
            worker.start()
        except RuntimeError:
            self.forget(rid, release)
            raise
        return EventResponse(self.consume(queue), token.cancel)

    # 요청 ID와 세션 점유를 함께 해제한다.
    def forget(self, rid, release):
        with self.lock:
            self.tokens.pop(rid, None)
        release()

    # 생성기를 소유하며 종료 이벤트는 세션 점유를 해제한 뒤에 전달한다.
    def produce(self, rid, body, token, loop, queue, release, check=None):
        # 서버가 먼저 종료된 경우 남은 생성을 취소한다.
        def push(item):
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:
                token.cancel()

        last = None
        with request_scope(rid):
            try:
                with closing(stream_chat(body.provider, body.session, body.prompt, self.db,
                                         project_id=body.project_id, task=body.task,
                                         cancel=token, check=check)) as events:
                    for item in events:
                        if item["type"] in TERMINAL:
                            last = item
                        else:
                            push(item)
            except Exception as exc:
                event("stream.adapter_failed", exc=exc)
                last = last or dict(type="ERROR", request_id=rid, code=classify(exc))
            finally:
                self.forget(rid, release)
                push(last)

    # 이벤트 루프를 막지 않고 종료 이벤트까지 순서대로 전송한다.
    async def consume(self, queue):
        while (item := await queue.get()) is not None:
            yield frame(item)
            if item["type"] in TERMINAL:
                return
