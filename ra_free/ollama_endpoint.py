"""로컬 Ollama의 주소와 설치 위치를 한곳에서 정한다. 다른 PC의 주소는 받지 않는다."""
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import shutil
import socket
import sys

HOST, DEFAULT = "127.0.0.1", 11434


# AIPet.exe가 정한 상태를 읽는다. own은 내장 엔진, shared는 설치된 Ollama, failed는 시작 실패, 빈 값은 직접 실행이다.
def mode():
    return os.getenv("RA_OLLAMA_MODE", "")


# 접속할 이 PC의 주소와 포트를 반환한다.
def address():
    value = os.getenv("RA_OLLAMA_PORT", "").strip()
    if not value:
        return HOST, DEFAULT
    if not (value.isascii() and value.isdigit() and 0 < int(value) < 65536):
        raise ValueError("RA_OLLAMA_PORT는 1~65535 사이의 숫자여야 합니다.")
    return HOST, int(value)


# httpx에 전달할 기본 주소를 만든다.
def url():
    return "http://%s:%d" % address()


# 포트를 쓰는 프로그램이 실제 Ollama인지 응답 형식까지 확인한다.
def answers(timeout=1):
    conn = HTTPConnection(*address(), timeout=timeout)
    try:
        conn.request("GET", "/api/version")
        with conn.getresponse() as response:
            return response.status == 200 and isinstance(json.loads(response.read(4096)).get("version"), str)
    except (OSError, HTTPException, ValueError, AttributeError):
        return False
    finally:
        conn.close()


# Ollama가 아닌 프로그램이라도 포트를 열어 두었는지 확인한다.
def occupied():
    try:
        with socket.create_connection(address(), 1):
            return not answers()
    except OSError:
        return False


# Windows 앱 목록에 등록된 Ollama의 설치 폴더를 찾는다.
def registered():
    if sys.platform != "win32":
        return []
    import winreg
    found = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall") as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                            if str(winreg.QueryValueEx(key, "DisplayName")[0]).startswith("Ollama"):
                                found.append(Path(winreg.QueryValueEx(key, "InstallLocation")[0]))
                    except OSError:
                        continue
        except OSError:
            continue
    return found


# 설치된 Ollama를 시작할 명령을 반환한다. 트레이 앱이 없으면 서버를 직접 실행한다.
def command():
    path = shutil.which("ollama")
    folders = [Path(os.getenv("LOCALAPPDATA", "")) / "Programs/Ollama", *registered(), *([Path(path).parent] if path else [])]
    for folder in folders:
        if folder.is_absolute() and (folder / "ollama app.exe").is_file():
            return [str(folder / "ollama app.exe")]
    return [path, "serve"] if path else None
