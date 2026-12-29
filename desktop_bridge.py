"""Windows 채팅 창과 로컬 엔진 간 JSON 통신."""
from contextlib import closing, suppress
from contextvars import copy_context
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event, Thread
import time
from main import load_env
from ra_free.diagnostics import event, request_scope, ProviderError, classify
from ra_free.database import DB, repository
from ra_free.core.cancellation import Cancellation, Cancelled
from ra_free.engine import chat, stream_chat
from ra_free.ollama_config import options, preload
from ra_free.providers import settings
from ra_free.rag import index as rag, management

# 오류 코드만 전달하는 엔진 이벤트에 덧붙일 사용자 안내.
GUIDE = {
    "MODEL_NOT_FOUND": "모델을 찾을 수 없습니다. .env의 OLLAMA_MODEL과 설치된 모델을 확인하세요.",
    "MODEL_HTTP": "Ollama가 요청을 처리하지 못했습니다. 잠시 후 다시 시도하세요.",
    "STREAM_CONNECTION": "Ollama에 연결할 수 없습니다. 실행 상태를 확인하고 다시 시도하세요.",
    "STREAM_TIMEOUT": "모델 응답이 지연되어 중단했습니다. GPU와 메모리 사용량을 확인하세요.",
    "STREAM_INTERRUPTED": "답변이 끝나기 전에 Ollama 연결이 종료되었습니다. 다시 시도하세요.",
    "STREAM_MODEL": "모델에서 생성 오류가 발생했습니다. 다시 시도하세요.",
    "STREAM_INVALID_RESPONSE": "모델이 올바른 답변을 반환하지 않았습니다. 다시 시도하세요.",
    "PRELOAD_FAILED": "모델을 미리 준비하지 못했습니다. Ollama와 모델 설정을 확인하세요.",
    "CONTEXT_LIMIT": "질문이나 지침이 입력 한도를 초과했습니다. 내용을 줄이거나 나누어 보내세요.",
    "CONFIG_OR_INPUT": "환경 설정과 입력 내용을 확인하세요.",
    "DATABASE": "대화 저장소 오류로 답변을 저장하지 못했습니다.",
}


# Ollama가 꺼진 경우 기본 설치 경로의 앱을 시작하고 연결을 기다린다.
def ensure_ollama(cancel=None):
    app = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama app.exe"
    for attempt in range(40):
        if cancel:
            cancel.check()
        try:
            with socket.create_connection(("127.0.0.1", 11434), timeout=0.5):
                return
        except OSError:
            if attempt == 0:
                if not app.is_file():
                    break
                subprocess.Popen([str(app)], cwd=app.parent, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            time.sleep(0.5)
    raise ProviderError("OLLAMA_START", "Ollama를 시작할 수 없습니다. 설치 및 실행 상태를 확인하세요.")


# 선택한 프로젝트가 없으면 일반 대화로 처리하고 잘못된 값은 거절한다.
def project_of(req):
    value = req.get("project_id")
    if value is not None and (type(value) is not int or value < 1):
        raise ValueError("프로젝트를 다시 선택하세요.")
    return value


# 프로젝트 목록을 조회하거나 폴더를 등록하고 변경된 파일을 색인한다.
def handle_project(req, db):
    result = {}
    if req["action"] == "index":
        key = project_of(req) or rag.register(db, req.get("path") or "")
        result = dict(project_id=key, **rag.refresh(db, key))
    return dict(projects=rag.projects(db), **result)


# 로컬 대화방을 조회하거나 질문을 엔진으로 전달한다.
def handle(req, db=DB):
    if req["action"] in ("projects", "index"):
        return handle_project(req, db)
    project = project_of(req)
    model, _ = settings("ollama")
    title = req["session"].strip()
    if not 1 <= len(title) <= 128:
        raise ValueError("대화방 이름은 1~128자로 입력하세요.")
    if req["action"] in ("overview", "preview"):
        if not project:
            raise ValueError("프로젝트를 선택하세요.")
        if req["action"] == "preview":
            return management.preview(db, project, title, model, req.get("question"), req.get("position"))
        data = management.overview(db, project)
        rows = repository.history(db, "ollama", model, title, limit=100, project_id=project)
        data["rows"] = [dict(id=r["id"], prompt=r["prompt"][:80], sources=r["sources"])
                        for r in reversed(rows) if r.get("sources")]
        return data
    if req["action"] == "send":
        ensure_ollama()
        sources = []
        answer = chat("ollama", title, req["prompt"], db, project_id=project, sources=sources)
        return dict(answer=answer, sources=sources)
    rooms = [r["session"] for r in repository.sessions(db, 200, 0, project_id=project)
             if r["provider"] == "ollama" and r["model"] == model]
    rows = repository.history(db, "ollama", model, title, limit=100, project_id=project)
    return dict(model=model, rooms=rooms, rows=rows)


# 오류 창과 로그에 동일한 추적 번호를 표시한다.
def dispatch():
    with request_scope() as rid:
        try:
            load_env()
            req = json.loads(sys.stdin.buffer.read())
            name = "desktop." + (req["action"] if req["action"] in ("send", "projects", "index") else "load")
            event(name + ".start")
            result = handle(req)
            event(name + ".done")
            return result
        except Exception as exc:
            event("desktop.failed", exc=exc)
            detail = str(exc) if isinstance(exc, (ValueError, ProviderError)) else "대화 처리에 실패했습니다."
            return dict(error=f"{detail}\n[{classify(exc)} / {rid}]")


# 종료 시 입력 객체 잠금이 남지 않도록 파이프에서 직접 한 행씩 읽는다.
def read_lines(fd):
    buffer = b""
    while chunk := os.read(fd, 65536):
        *lines, buffer = (buffer + chunk).split(b"\n")
        yield from lines
    if buffer:
        yield buffer


# 중지 행이나 부모 프로세스의 연결 종료를 감지해 같은 취소 토큰을 호출한다.
def listen(lines, rid, token, closed):
    try:
        for line in lines:
            try:
                req = json.loads(line)
            except ValueError:
                continue
            # START 수신 전에는 요청 ID 없이도 이 프로세스의 유일한 요청을 중지할 수 있다.
            if (isinstance(req, dict) and req.get("action") == "cancel"
                    and req.get("request_id") in (None, rid)):
                token.cancel()
    finally:
        token.cancel()
        closed.set()


# 준비 상태를 알리면서 Ollama를 시작하고 설정에 따라 모델을 미리 올린다.
def prepare_model(emit, token, db):
    ensure_ollama(token)
    if options(None)["keep_alive"] == 0:
        emit(dict(type="PRELOAD_SKIPPED"))
        return
    emit(dict(type="MODEL_LOADING"))
    emit(dict(type="PRELOAD_READY", model=preload(db)["model"]))


# 엔진 이벤트를 저장 완료까지 순서대로 창에 전달한다.
def stream_answer(req, emit, token, db):
    title, prompt = req.get("session"), req.get("prompt")
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 128:
        raise ValueError("대화방 이름은 1~128자로 입력하세요.")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("질문을 입력하세요.")
    project = project_of(req)
    # 시작 대기 중 취소되면 엔진이 START와 CANCELLED를 차례로 반환한다.
    with suppress(Cancelled):
        ensure_ollama(token)
    with closing(stream_chat("ollama", title.strip(), prompt, db, project_id=project,
                             cancel=token)) as events:
        for item in events:
            emit(item)


# 관리 화면에 파일 검사 진행률과 최종 커밋 결과를 전달한다.
def reindex(req, emit, token, db):
    key = project_of(req)
    if not key:
        raise ValueError("프로젝트를 선택하세요.")
    emit(dict(type="START"))
    excluded = []

    def report(done, total):
        emit(dict(type="INDEX_PROGRESS", done=done, total=total))

    result = rag.refresh(db, key, progress=report, check=token.check, excluded=excluded, retry_documents=True)
    data = management.overview(db, key, inspect=False)
    data.update(result, excluded=excluded)
    emit(dict(type="COMPLETED", report=data))


# 수동 갱신으로만 원문 벡터를 생성한다. 중지하면 완료된 묶음은 유지한다.
def update_vectors(req, emit, token, db):
    import httpx
    from ra_free.rag.embeddings import build

    key = project_of(req)
    if not key:
        raise ValueError("프로젝트를 선택하세요.")
    emit(dict(type="START"))
    token.check()
    result = rag.refresh(db, key)
    if result["truncated"] or result["failures"]:
        raise ValueError("파일 색인 한도 또는 제외·실패 내역을 확인하세요.")
    ensure_ollama(token)

    def progress(done, total):
        token.check()
        emit(dict(type="INDEX_PROGRESS", done=done, total=total))

    token.check()
    with httpx.Client(base_url="http://127.0.0.1:11434", trust_env=False, timeout=120) as client:
        count = build(db, key, client, progress=progress)
    token.check()
    emit(dict(type="COMPLETED", done=count))


# 요청 하나를 처리하고 이벤트마다 JSON 한 줄을 즉시 내보낸다.
def serve_stream(fd, out, db=DB):
    lines = read_lines(fd)
    token, closed = Cancellation(), Event()
    ended = False
    with request_scope() as rid:
        # 창이 먼저 닫혀 출력할 수 없으면 생성을 취소한다.
        def emit(item):
            nonlocal ended
            if item["type"] == "ERROR" and "message" not in item:
                item = dict(item, message=GUIDE.get(item["code"], "대화 처리에 실패했습니다."))
            ended = ended or item["type"] in ("COMPLETED", "CANCELLED", "ERROR")
            try:
                out.write(json.dumps(dict(request_id=rid) | item, ensure_ascii=True).encode() + b"\n")
                out.flush()
            except (OSError, ValueError):
                token.cancel()

        # 처리 오류를 화면과 로그에 같은 추적 번호로 남긴다.
        def guarded(work, *args):
            try:
                work(*args)
            except Cancelled:
                emit(dict(type="CANCELLED"))
            except Exception as exc:
                event("desktop.failed", exc=exc)
                if not ended:
                    detail = dict(message=str(exc)) if isinstance(exc, ValueError) else {}
                    emit(dict(type="ERROR", code=classify(exc), **detail))

        # 첫 행을 해석하고 이후 입력은 제어 스레드에 넘긴다.
        def start():
            load_env()
            try:
                req = json.loads(next(lines, b""))
            except ValueError as exc:
                raise ValueError("잘못된 요청 형식입니다.") from exc
            action = req.get("action") if isinstance(req, dict) else None
            if action not in ("stream", "preload", "vectors", "reindex"):
                raise ValueError("지원하지 않는 요청입니다.")
            Thread(target=listen, args=(lines, rid, token, closed), daemon=True).start()
            event(f"desktop.{action}.start")
            if action == "stream":
                stream_answer(req, emit, token, db)
            elif action == "reindex":
                reindex(req, emit, token, db)
            elif action == "vectors":
                update_vectors(req, emit, token, db)
            else:
                # 사전 로딩은 저장할 내용이 없으므로 창이 닫히면 완료를 기다리지 않는다.
                Thread(target=copy_context().run, daemon=True,
                       args=(preload_job,)).start()
                closed.wait()
            event(f"desktop.{action}.closed")

        # 사전 로딩이 끝나면 대기 중인 주 스레드를 깨운다.
        def preload_job():
            guarded(prepare_model, emit, token, db)
            closed.set()

        guarded(start)


if __name__ == "__main__":
    if sys.argv[1:] == ["--stream"]:
        protocol, sys.stdout = sys.stdout.buffer, sys.stderr
        serve_stream(0, protocol)
    else:
        print(json.dumps(dispatch(), ensure_ascii=True))
