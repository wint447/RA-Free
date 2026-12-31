"""프로젝트 검증 전용 실행기. 사용자가 검토한 고정 인자만 셸 없이 실행한다."""
from dataclasses import dataclass
from hashlib import sha256
import os
import json
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
from threading import Event, Thread
from time import monotonic

from ..core.cancellation import Cancelled
from ..database import db_engine
from ..database.repositories import tasks
from ..rag.index import project_root
from ..rag.verification import read_verified
from ..rag.scanner import safe_path
from ..paths import PACKAGED
from .registry import load

SECONDS = 120
LIMIT = 65536
DESKTOP = ("desktop/Chat.cs", "desktop/ProjectManager.cs", "desktop/ExternalConfirm.cs", "desktop/EditConfirm.cs")
PRESETS = {
    "desktop": (("/nologo", "/utf8output", "/target:winexe", "/optimize+", "/codepage:65001", "/reference:System.Windows.Forms.dll",
                 "/reference:System.Drawing.dll", "/reference:System.Web.Extensions.dll"),
                "RA-Free Windows 앱을 빌드하고 build/RA-Free-check.exe를 생성하거나 교체합니다. 실행 중인 앱은 유지합니다."),
    "test": (("-B", "-m", "unittest", "discover", "-s", "tests"), "tests 폴더의 unittest 테스트 코드를 실행합니다."),
    "pytest": (("-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"), "pytest 및 프로젝트 플러그인을 실행합니다."),
    "check": (("-m", "compileall", "-q", "-x", r"[/\\](\.venv|venv|\.git|node_modules|build|dist|data)[/\\]", "."),
              "Python 소스를 컴파일하며 __pycache__에 바이트코드를 만듭니다."),
    "build": (("-m", "pip", "wheel", ".", "--no-deps", "--no-build-isolation", "--no-index", "--wheel-dir", "dist"),
              "프로젝트 빌드 코드를 실행하고 dist에 휠을 생성합니다. 빌드 도구가 미리 설치되어 있어야 합니다."),
}


@dataclass(frozen=True)
class Plan:
    root: Path
    kind: str
    argv: tuple
    identity: tuple


def plan(db, project, kind):
    """명령 이름만 입력받고 작업 경로와 실행 파일은 등록된 프로젝트에서 결정한다."""
    if type(project) is not int or project < 1 or not isinstance(kind, str) or kind not in PRESETS:
        raise ValueError("프로젝트와 명령 이름을 확인하세요.")
    enabled, disabled = load(db)
    if not enabled or "suggest_check" in disabled:
        raise ValueError("검증 도구가 꺼져 있습니다.")
    root = project_root(db, project)
    if not root.is_dir() or not safe_path(root, root):
        raise ValueError("프로젝트 경로를 확인하세요.")
    if kind == "test" and not (root/"tests").is_dir():
        raise ValueError("tests 폴더가 없습니다.")
    exe = root / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    if not exe.is_file():
        # 배포판의 Python은 프로젝트 폴더를 읽지 않으므로 파일만 검사하는 문법 검사에만 쓴다.
        if PACKAGED and kind not in ("check", "desktop"):
            raise ValueError("이 프로젝트의 .venv가 없어 실행할 수 없습니다. 프로젝트 폴더에 가상환경을 만든 뒤 다시 시도하세요.")
        exe = Path(sys.executable)
    args = ("-X", "utf8", *PRESETS[kind][0])
    if kind == "desktop":
        if os.name != "nt" or not all((root / f).is_file() and safe_path(root, root / f) for f in DESKTOP):
            raise ValueError("RA-Free 프로젝트 루트와 Windows 빌드 환경을 확인하세요.")
        exe = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        args = (*PRESETS[kind][0], "/out:" + str(root / "build" / "RA-Free-check.exe"),
                *(str(root / f) for f in DESKTOP))
        validate_output(root)
    if not exe.is_absolute() or not exe.is_file():
        raise ValueError("검증용 실행 파일을 확인하세요.")
    info = exe.stat()
    return Plan(root, kind, (str(exe), *args),
                (root.stat().st_ino, info.st_ino, info.st_size, info.st_mtime_ns))


def validate_output(root):
    """빌드 산출물이 링크를 따라 다른 파일을 덮어쓰지 않게 한다."""
    folder = root / "build"
    target = folder / "RA-Free-check.exe"
    if (os.path.lexists(folder) and (not folder.is_dir() or not safe_path(root, folder))
            or os.path.lexists(target) and (not target.is_file() or not safe_path(root, target) or target.stat().st_nlink != 1)):
        raise ValueError("빌드 경로 또는 출력 파일을 확인하세요.")


def suggest(args, scope):
    """모델이 제안해도 프로세스를 생성하지 않는다."""
    item = plan(scope.path, scope.project_id, args["kind"])
    return dict(command="/run " + item.kind, status="미실행 · 사용자가 명령을 입력하고 승인해야 합니다.")


def environment():
    """부모 프로세스에 로드된 API 키와 Python 시작 옵션을 상속하지 않는다."""
    names = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "TEMP", "TMP", "HOME",
             "USERPROFILE", "LOCALAPPDATA", "APPDATA", "COMSPEC", "LANG", "LC_ALL", "PROGRAMFILES"}
    env = {k: v for k, v in os.environ.items() if k.upper() in names}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PIP_DISABLE_PIP_VERSION_CHECK="1", NO_COLOR="1")
    return env


def display(raw, root):
    """결과는 화면에만 보낸다. 인증 정보처럼 보이는 행과 로컬 경로를 가린다."""
    text = raw.decode("utf8", "replace").replace("\r\n", "\n")
    for path, alias in ((root, "<project>"), (Path.home(), "<home>")):
        for name in (str(path), path.as_posix()):
            text = re.sub(re.escape(name), alias, text, flags=re.I)
    text = re.sub(r"(?im)^.*(?:api[_-]?key|password|passwd|secret|authorization|bearer\s|token\s*[:=]|sk-[\w-]{12,}|AIza[\w-]{20,}|BEGIN .*PRIVATE KEY).*?$",
                  "[인증 정보 포함 가능 행 숨김]", text)
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)


# Windows에서는 실행 허용 신호를 보내기 전에 격리된 중계 프로세스를 Job에 넣는다.
# 중계 프로세스가 종료되거나 앱이 끊어져 핸들이 닫히면 하위 프로세스도 정리한다.
GATE = """import subprocess,sys
if sys.stdin.buffer.read(1) != b'1': sys.exit(125)
sys.exit(subprocess.call(sys.argv[1:],stdin=subprocess.DEVNULL))
"""


def windows_job(proc):
    import ctypes as c
    from ctypes import wintypes as w
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    handle = w.HANDLE(job)
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, BasicLimitInformation.LimitFlags
    limits = c.create_string_buffer(144 if c.sizeof(c.c_void_p) == 8 else 112)
    w.DWORD.from_buffer(limits, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not kernel.SetInformationJobObject(handle, 9, c.byref(limits), c.sizeof(limits))
            or not kernel.AssignProcessToJobObject(handle, w.HANDLE(int(proc._handle)))):
        error = c.get_last_error()
        kernel.CloseHandle(handle)
        raise c.WinError(error)
    return lambda: kernel.CloseHandle(handle)


def execute(item, token, *, seconds=SECONDS, limit=LIMIT):
    """출력과 시간을 제한하고 중지 시 실행 트리 전체를 정리한다."""
    token.check()
    started = monotonic()
    if item.kind == "desktop":
        validate_output(item.root)
        (item.root / "build").mkdir(exist_ok=True)
        validate_output(item.root)
    windows = os.name == "nt"
    argv = [sys._base_executable, "-I", "-S", "-c", GATE, *item.argv] if windows else item.argv
    proc = subprocess.Popen(argv, cwd=item.root, env=environment(), shell=False,
        stdin=subprocess.PIPE if windows else subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, start_new_session=not windows,
        creationflags=subprocess.CREATE_NO_WINDOW if windows else 0)
    data, overflow = bytearray(), Event()
    release = reader = None

    def collect():
        while chunk := proc.stdout.read1(4096):
            space = limit - len(data)
            data.extend(chunk[:space])
            if len(chunk) > space:
                overflow.set()
                return

    try:
        if windows:
            release = windows_job(proc)
            token.check()
            proc.stdin.write(b"1")
            proc.stdin.close()
        reader = Thread(target=collect, daemon=True)
        reader.start()
        state = None
        while proc.poll() is None:
            token.check()
            if overflow.wait(0.04):
                state = "output_limit"
                break
            if monotonic() - started >= seconds:
                state = "timeout"
                break
    finally:
        if windows:
            if release:
                release()
            elif proc.poll() is None:
                proc.kill()
            if not proc.stdin.closed:
                proc.stdin.close()
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.wait(timeout=5)
        if reader:
            reader.join(timeout=2)
        proc.stdout.close()
    token.check()
    if overflow.is_set():
        state = "output_limit"
    if not state:
        state = "passed" if proc.returncode == 0 else "failed"
        if item.kind == "test":
            runs = re.findall(rb"(?m)^Ran (\d+) tests? in ", data)
            if proc.returncode == 5 or (proc.returncode == 0 and (not runs or int(runs[-1]) == 0)):
                state = "no_tests"
        elif item.kind == "pytest" and proc.returncode == 5:
            state = "no_tests"
    return dict(state=state, exit_code=proc.returncode, content=display(data, item.root),
                elapsed_ms=round((monotonic()-started)*1000))


def review_text(item):
    """수동 실행과 Agent가 동일한 경로, 인자 및 영향을 표시한다."""
    return (f"작업 폴더\n{item.root}\n\n실행 파일\n{item.argv[0]}\n\n인자\n{subprocess.list2cmdline(item.argv[1:])}"
            f"\n\n{PRESETS[item.kind][1]}\n시간 제한 {SECONDS}초 · 출력 제한 {LIMIT//1024} KiB\n\n"
            "프로젝트 코드가 사용자 권한으로 실행되어 파일을 변경하거나 네트워크를 사용할 수 있습니다. 신뢰하는 프로젝트만 실행하세요.")


def saved_target(req, db, root):
    """말풍선이 참조한 저장 작업과 현재 파일이 같은 프로젝트·내용인지 확인한다."""
    if "task_id" not in req:
        return None
    key = req["task_id"]
    if type(key) is not int or not 0 < key < 2**63:
        raise ValueError("작업 번호가 올바르지 않습니다.")
    task = tasks.get(db_engine(db),req["project_id"],key)
    meta = task.plan_json
    expected = None
    if meta.get("creation")=="create" and meta.get("creation_verified"):
        expected = meta.get("expected")
    elif meta.get("pet_edit") and meta.get("saved"):
        expected = meta.get("applied")
    if (task.state!="DONE" or not task.target_path or not expected or meta.get("root")!=str(root)
            or project_root(db,req["project_id"])!=root):
        raise ValueError("현재 프로젝트의 저장 완료된 파일 작업을 선택하세요.")
    _, raw = read_verified(root,task.target_path)
    if raw is None or sha256(raw).hexdigest()!=expected:
        raise ValueError("저장 이후 파일이 변경되었거나 접근할 수 없습니다. 현재 내용을 확인하세요.")
    return task.target_path


def confirm(req, db, emit, lines, token):
    """같은 EXE 연결에서 검토한 명령만 한 번 승인받는다."""
    project, kind = req.get("project_id"), req.get("kind")
    item = plan(db, project, kind)
    nonce = secrets.token_hex(24)
    path = saved_target(req,db,item.root)
    message = review_text(item)
    if path:
        message = f"작업 #{req['task_id']} · {path}\n검증 범위는 프로젝트 전체입니다.\n\n" + message
    emit(dict(type="COMMAND_REVIEW", approval=nonce, message=message))
    started = monotonic()
    try:
        answer = json.loads(next(lines, b"{}"))
    except ValueError:
        raise Cancelled
    if (not isinstance(answer, dict) or answer.get("action") != "approve_command"
            or answer.get("approval") != nonce or answer.get("approved") is not True):
        raise Cancelled
    if monotonic()-started > 300 or plan(db, project, kind) != item:
        raise ValueError("승인이 만료됐거나 실행 정보가 바뀌었습니다. 다시 확인하세요.")
    saved_target(req,db,item.root)
    return item
