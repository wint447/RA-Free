"""첫 실행에 필요한 PC 사양, 저장 공간과 받을 용량을 확인한다. 결과는 화면에만 보여주고 로그에 남기지 않는다."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryFile

from .ollama_endpoint import mode

GB = 10 ** 9
# 기본 모델과 4096토큰 대화에 필요한 메모리의 어림값이다.
FREE_MEMORY = 4 * GB
# 이보다 작은 전용 메모리는 내장 그래픽의 예약 공간으로 본다.
VIDEO_MEMORY = 2 * GB


# 점검 한 건의 이름, 상태(ok, warn, fail)와 안내를 묶는다.
def row(name, state, detail):
    return dict(name=name, state=state, detail=detail)


# 용량을 소수 한 자리 GB로 표시한다.
def size_text(value):
    return f"{value / GB:.1f} GB"


# Windows가 보고하는 메모리 상태를 담는다.
class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
        (name, ctypes.c_ulonglong) for name in ("total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended")]


# 전체 메모리와 지금 쓸 수 있는 메모리를 바이트로 반환한다.
def memory():
    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("메모리 조회 실패")
    return status.total, status.free


# 64비트 프로그램을 변환해서 실행하는 ARM PC인지 확인한다.
def is_arm():
    process, native = ctypes.c_ushort(), ctypes.c_ushort()
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    ok = kernel.IsWow64Process2(ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(process), ctypes.byref(native))
    return bool(ok) and native.value == 0xAA64


# 그래픽카드 이름과 전용 메모리를 드라이버 등록 정보에서 읽는다.
def graphics():
    import winreg
    found = {}
    path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    name = str(winreg.QueryValueEx(key, "DriverDesc")[0])
                    try:
                        size = int(winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0])
                    except (OSError, TypeError, ValueError):
                        size = 0
                    found[name] = max(size, found.get(name, 0))
            except OSError:
                # 읽을 권한이 없는 항목은 그래픽카드 정보가 아니다.
                continue
    return found


# 지원하는 Windows와 프로세서인지 표시한다.
def system_row():
    version = sys.getwindowsversion()
    name = f"Windows {11 if version.build >= 22000 else 10}"
    if is_arm():
        return row("Windows", "warn", f"{name}, ARM 프로세서. 변환해서 실행하므로 느리거나 동작하지 않을 수 있습니다.")
    if version.build < 19045:
        return row("Windows", "warn", f"{name} 이전 버전입니다. Windows 업데이트를 권장합니다.")
    return row("Windows", "ok", f"{name} 64비트")


# 전체 메모리와 현재 여유를 함께 보고 부족한 이유를 구분한다.
def memory_row():
    total, free = memory()
    text = f"{round(total / 1024 ** 3)} GB 중 {free / 1024 ** 3:.1f} GB 사용 가능"
    if total < 7.5 * GB:
        return row("메모리", "warn", text + ". 8 GB 이상을 권장하며 느리거나 답하지 못할 수 있습니다.")
    if free < FREE_MEMORY:
        return row("메모리", "warn", text + ". 다른 프로그램을 닫으면 더 빠르게 답합니다.")
    return row("메모리", "ok", text)


# 전용 메모리가 있는 그래픽카드가 없으면 답변이 느릴 수 있다고 알린다.
def graphics_row():
    cards = [(size, name) for name, size in graphics().items() if size >= VIDEO_MEMORY]
    if not cards:
        return row("그래픽카드", "warn", "전용 그래픽카드가 없습니다. 대화는 할 수 있지만 답변이 느릴 수 있습니다.")
    size, name = max(cards)
    # 내장 엔진은 그래픽 드라이버의 Vulkan을 사용한다.
    driver = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "vulkan-1.dll"
    if mode() == "own" and not driver.is_file():
        return row("그래픽카드", "warn", f"{name}. 그래픽 드라이버를 업데이트하면 더 빠르게 답합니다.")
    return row("그래픽카드", "ok", f"{name} {round(size / 1024 ** 3)} GB")


# Ollama가 모델을 저장하는 폴더를 정한다. 내장 엔진의 위치는 AIPet이 환경 변수로 알려준다.
def model_folder():
    return Path(os.getenv("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


# 아직 만들지 않은 폴더는 가장 가까운 상위 폴더의 드라이브에서 남은 공간을 읽는다.
def free_space(folder):
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return shutil.disk_usage(folder).free


# 서비스 계정처럼 홈 디렉터리가 없는 경우에도 다른 진단은 계속한다.
def folder_label():
    try:
        return str(model_folder())
    except (OSError, RuntimeError):
        return "위치 확인 불가"


# 남은 공간과 저장 권한을 확인한다. 받을 용량이 있으면 부족할 때 시작하지 못하게 한다.
def storage_row(size=0):
    folder = model_folder()
    free = free_space(folder)
    text = f"{folder.anchor} {size_text(free)} 사용 가능"
    if size and folder.is_dir():
        try:
            with TemporaryFile(dir=folder):
                pass
        except OSError:
            return row("저장 공간", "fail", "모델 폴더에 저장할 권한이 없습니다.")
    if free < size:
        return row("저장 공간", "fail", f"{text}. {size_text(size)}가 필요합니다. 공간을 비운 뒤 다시 확인하세요.")
    if free - size < 5 * GB:
        return row("저장 공간", "warn", text + (". 받은 뒤 남는 공간이 적습니다." if size else ". 남은 공간이 적습니다."))
    return row("저장 공간", "ok", text)


# 조회 하나가 실패해도 나머지를 계속 확인한다.
def safe(name, work, *args):
    try:
        return work(*args)
    except Exception:
        return row(name, "warn", "확인하지 못했습니다. 사용은 계속할 수 있습니다.")


# 네트워크 없이 볼 수 있는 PC 상태를 모은다.
def machine(size=0):
    return [safe("Windows", system_row), safe("메모리", memory_row), safe("그래픽카드", graphics_row),
            safe("저장 공간", storage_row, size)]


# 모델 목록 서버에서 파일별 크기만 읽는다. 받을 모델이 있을 때만 부른다.
def remote_files(name):
    import httpx
    model, _, tag = name.partition(":")
    answer = httpx.get(f"https://registry.ollama.ai/v2/library/{model}/manifests/{tag or 'latest'}", timeout=5)
    answer.raise_for_status()
    data = answer.json()
    return {item["digest"]: int(item["size"]) for item in (data["config"], *data["layers"])}


# 받다 만 파일은 전체 크기로 표시되므로 Ollama가 조각마다 기록한 실제 받은 양을 더한다.
def received(blobs, name):
    done = 0
    for part in blobs.glob(name + "-partial-*"):
        try:
            done += max(0, int(json.loads(part.read_text(encoding="utf8"))["Completed"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return done


# 모델 파일 목록이 없으면 다른 모델의 조각을 차감하지 않고 안내용 전체 크기를 사용한다.
def remaining(size, files=None):
    blobs = model_folder() / "blobs"
    if not files:
        return size
    need = 0
    for digest, total in files.items():
        name = digest.replace(":", "-")
        if not (blobs / name).is_file() or (blobs / name).stat().st_size != total:
            need += max(0, total - received(blobs, name))
    return need


# 첫 화면과 실제 다운로드 직전에 동일한 기준으로 대상 모델의 남은 용량을 계산한다.
def download_size(name, size):
    try:
        files = remote_files(name)
    except Exception:
        files = None
    try:
        need = remaining(size, files)
    except (OSError, RuntimeError):
        return size, bool(files), False
    return need, bool(files), bool(files and need < sum(files.values()))


def plan(name, size):
    need, online, resume = download_size(name, size)
    network = (row("인터넷", "ok", "연결됨") if online else
               row("인터넷", "warn", "모델 서버에 연결하지 못했습니다. 전체 용량을 기준으로 표시합니다."))
    checks = [*machine(need), network]
    return dict(checks=checks, size=need, resume=resume, folder=folder_label(),
                blocked=any(item["state"] == "fail" for item in checks))
