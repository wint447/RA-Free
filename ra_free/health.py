"""AI 서버, 모델, DB 연결 상태를 화면에 보여줄 문장으로 정리한다."""
from . import environment, external, paths, recovery, model_registry as registry, model_setup
from .database import DB, backend, db_engine, repository
from .diagnostics import classify, event
from .environment import row
from .ollama_endpoint import address, mode, occupied
from .providers import local_model
from .rag import index as rag
from .rag.embeddings import MODEL as VECTOR_MODEL


# 원문 예외에는 접속 정보가 있을 수 있으므로 로그 코드와 고정 안내만 보여준다.
def failed(name, exc, detail, code=None):
    event("health.failed", exc=exc, code=code)
    code = code or classify(exc)
    return dict(row(name, "fail", f"{detail} [{code}]"), code=code)


# DB에 실제로 접속해 저장소 종류와 등록된 프로젝트를 확인한다.
def check_store(db):
    kind = "PostgreSQL" if db == DB and backend() == "postgresql" else "SQLite"
    if recovery.supported(db):
        # 손상되거나 더 새 버전인 파일은 변환을 시도하기 전에 구분한다.
        code = recovery.problem(db)
        if code:
            event("health.failed", code=code)
            return [dict(row("대화 저장소", "fail", f"{recovery.GUIDE[code]} [{code}]"), code=code)], None
    try:
        repository.ensure_ready(db)
        with db_engine(db).connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        rows = rag.projects(db)
        name = local_model(db)[0]
    except Exception as exc:
        code = recovery.cause(exc) if recovery.supported(db) else None
        if code:
            return [failed("대화 저장소", exc, recovery.GUIDE[code], code)], None
        return [failed("대화 저장소", exc, "연결하지 못했습니다. PostgreSQL 서비스와 .env의 DB 설정을 확인하세요." if kind == "PostgreSQL"
                       else "대화 파일을 열지 못했습니다. 데이터 폴더의 쓰기 권한과 남은 용량을 확인하세요.")], None
    files = [f"{item['name']} {item['files']}개" for item in rows if item["files"]]
    index = (row("프로젝트 색인", "ok", ", ".join(files)) if files
             else row("프로젝트 색인", "warn", "색인한 파일이 없습니다. 프로젝트를 선택하고 질문하면 색인합니다."))
    return [row("대화 저장소", "ok", f"{kind} 연결됨"), index], name


# AI 서버에 연결하지 못한 이유를 실행 파일, 모델 폴더, 포트 순서로 구분한다.
def engine_problem(exc, setup):
    if setup["state"] == "engine":
        location = paths.DATA / "aipet-model-location.txt"
        if not (paths.ROOT.parent / "ollama" / "ollama.exe").is_file():
            return failed("AI 엔진", exc, "내장 엔진 파일이 없습니다. 설치 파일을 같은 위치에 다시 실행하세요. 대화는 유지됩니다.", "ENGINE_MISSING")
        if location.is_file() and not paths.Path(location.read_text("utf8").strip()).is_dir():
            return failed("AI 엔진", exc, "모델을 저장한 드라이브나 폴더를 찾지 못했습니다. 드라이브를 연결하거나 위에서 기본 위치로 되돌리세요.", "MODEL_FOLDER")
        return failed("AI 엔진", exc, "내장 엔진을 시작하지 못했습니다. 다시 검사하거나 AIPet을 다시 시작하세요.", "ENGINE_STOPPED")
    if occupied():
        return failed("Ollama", exc, f"다른 프로그램이 {address()[1]}번 포트를 사용하고 있습니다. 그 프로그램을 끝낸 뒤 다시 검사하세요.", "PORT_CONFLICT")
    if setup["state"] == "missing":
        return failed("Ollama", exc, "설치되지 않았습니다. 위의 안내에서 설치한 뒤 다시 검사하세요.", "OLLAMA_MISSING")
    return failed("Ollama", exc, "연결하지 못했습니다. Ollama를 실행한 뒤 다시 검사하세요.", "OLLAMA_STOPPED")


# 설치 목록만 읽어 모델을 메모리에 올리지 않고 확인한다.
def check_models(name, stored=True):
    try:
        rows = registry.installed()
    except Exception as exc:
        setup = model_setup.offline()
        return [engine_problem(exc, setup)], [], setup
    names = [item["name"] for item in rows if item["selectable"]]
    own = mode() == "own"
    checks = [row("AI 엔진" if own else "Ollama", "ok", f"{'내장 엔진 ' if own else ''}연결됨, 대화 모델 {len(names)}개 설치")]
    if not name and not stored:
        checks.append(row("대화 모델", "warn", "대화 저장소를 복구하면 선택한 모델을 확인할 수 있습니다."))
    elif not name:
        checks.append(row("대화 모델", "fail", "선택한 모델이 없습니다. 위의 로컬 AI 모델에서 고르거나 새로 받으세요."))
    elif registry.full_name(name) in names:
        checks.append(row("대화 모델", "ok", name))
    else:
        checks.append(row("대화 모델", "fail", f"{name} 모델을 쓸 수 없습니다. 위의 로컬 AI 모델에서 다른 모델을 고르세요."))
    setup = model_setup.describe(rows, name)
    setup["storage"] = environment.folder_label()
    setup["own"] = own
    managed = {m["name"] for m in (*model_setup.CATALOG, model_setup.SEARCH)}
    setup["inventory"] = [dict(name=r["name"], size=r.get("size") or 0,
                               managed=r["name"] in managed) for r in rows]
    setup["vectorReady"] = any(item["name"] == VECTOR_MODEL for item in rows)
    if setup["vectorReady"]:
        checks.append(row("검색용 모델", "ok", VECTOR_MODEL))
    else:
        checks.append(row("검색용 모델", "warn", "없음. 낱말 검색만 사용합니다. 모델 설정에서 검색용 모델을 받을 수 있습니다."))
        setup["offers"].append(model_setup.SEARCH)
    return checks, names, setup


# 한쪽이 실패해도 나머지를 계속 검사한다. 키와 접속 정보는 결과에 넣지 않는다.
def inspect(db):
    store, name = check_store(db)
    stored = name is not None
    if not stored:
        # DB가 꺼져 있어도 .env의 모델은 확인할 수 있다.
        name = local_model()[0]
    models, names, setup = check_models(name, stored)
    outside = external.choices()
    text = ", ".join(f"{item['provider']} {item['model']}" for item in outside)
    keys = row("외부 AI", "ok", f"설정됨: {text} (키 유효성은 검사하지 않음)" if outside else "설정하지 않음 (선택 사항)")
    return dict(checks=models + store + environment.machine() + [keys], names=names, setup=setup,
                backups=recovery.backups(db) if recovery.supported(db) else None,
                model=registry.full_name(name) if name else None)
