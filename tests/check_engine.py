"""배포 폴더의 내장 Ollama 선택, 실제 답변, 중단과 종료를 확인한다. packaging/build.py --mode installed를 먼저 실행한다.

사용 중인 Ollama는 건드리지 않는다. 모델은 하드 링크로 읽으므로 원본 모델 폴더와 같은 드라이브에서 실행한다."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from fake_ollama import FakeOllama

MODEL = "library/qwen3/4b-instruct"
MODELS = Path(os.getenv("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


# 실행 중인 프로세스인지 확인한다.
def alive(pid):
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True).stdout
    return f'"{pid}"'.encode() in out


# 배포 폴더에서 시험 하나를 실행할 설정을 만든다.
def start(program, data, port, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OLLAMA_", "RA_"))}
    env |= dict(AIPET_DATA_DIR=str(data), AIPET_OLLAMA_PORT=str(port))
    return subprocess.Popen([str(program / "EngineFlow.exe"), *args], cwd=program, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)


# 끝까지 실행하고 출력한 줄을 돌려준다.
def run(*args):
    job = start(*args)
    text = job.communicate(timeout=150)[0].decode("utf8", "replace")
    assert job.returncode == 0, text
    return text.splitlines()


# 원본을 바꾸지 않도록 대화 모델 하나의 파일만 연결한다.
def link_model(data):
    source = MODELS / "manifests" / "registry.ollama.ai" / MODEL
    manifest = json.loads(source.read_text("utf8"))
    place = data / "models" / source.relative_to(MODELS)
    place.parent.mkdir(parents=True)
    shutil.copyfile(source, place)
    (data / "models" / "blobs").mkdir()
    for item in (manifest["config"], *manifest["layers"]):
        name = item["digest"].replace(":", "-")
        os.link(MODELS / "blobs" / name, data / "models" / "blobs" / name)


# 받은 모델이 있으면 실행 중인 Ollama가 있어도 내장 엔진으로 실제 답변을 만든다.
def chat(program, data, port):
    link_model(data)
    server = FakeOllama()
    try:
        lines = run(program, data, server.server_port, "chat")
    finally:
        server.stop()
    assert lines[0].startswith("PRELOAD_READY") and lines[1].startswith("COMPLETED") and "서울" in lines[1], lines
    assert "mode=own" in lines[2] and "AI 엔진/ok/ready" in lines[2], lines
    assert not alive(lines[2].split("pid=")[1].split()[0])
    assert (data / "ollama" / ".ollama" / "id_ed25519").is_file()


# 그래픽 드라이버의 Vulkan을 읽을 수 없는 PC에서는 CPU로 답한다.
def processor(program, data, port):
    copy = data.parent / "vulkan 없음"
    shutil.copytree(program, copy)
    (copy / "ollama" / "lib" / "ollama" / "vulkan" / "vulkan-1.dll").write_text("broken")
    link_model(data)
    lines = run(copy, data, port, "chat")
    assert "서울" in lines[1] and "mode=own" in lines[2], lines


# 응답하는 Ollama는 다시 쓰고 AIPet이 끝나도 그대로 둔다.
def shared(program, data, port):
    server = FakeOllama()
    try:
        lines = run(program, data, server.server_port, "once")
        assert f"mode=shared port={server.server_port} pid=0 Ollama/ok/download" in lines[0], lines
        with socket.create_connection(server.server_address, 2):
            pass
        assert not (data / "models").exists()
    finally:
        server.stop()


# 다른 프로그램이 기본 포트를 쓰면 그 프로그램은 두고 옆 포트에서 시작한다.
def conflict(program, data, port):
    with socket.create_server(("127.0.0.1", port)):
        lines = run(program, data, port, "once")
    assert "mode=own" in lines[0] and f"port={port} " not in lines[0] and "AI 엔진/ok/download" in lines[0], lines


# 엔진이 멈추면 두 번까지 다시 시작하고 그 뒤에는 반복하지 않는다.
def crash(program, data, port):
    lines = run(program, data, port, "crash")
    assert ["mode=own" in line for line in lines[:4]] == [True, True, True, False], lines
    assert "mode=failed" in lines[3] and "AI 엔진/fail/engine" in lines[3], lines


# AIPet이 비정상 종료돼도 내장 엔진이 남지 않는다.
def killed(program, data, port):
    job = start(program, data, port, "hang")
    pid = job.stdout.readline().decode("utf8").split("pid=")[1].split()[0]
    assert alive(pid)
    job.kill()
    job.communicate()
    for _ in range(50):
        if not alive(pid):
            return
        time.sleep(0.1)
    raise AssertionError("엔진이 남아 있습니다.")


# 시험용 실행 파일을 만들고 서로 다른 데이터 폴더와 포트에서 동시에 확인한다.
def main():
    failed = 0
    place = ROOT / "build"
    if place.resolve().drive.upper() != MODELS.resolve().drive.upper():
        place = MODELS.parent
    with tempfile.TemporaryDirectory(prefix="check-engine-", dir=place.resolve(), ignore_cleanup_errors=True) as folder:
        base = Path(folder)
        program = base / "프로그램"
        shutil.copytree(Path(os.getenv("AIPET_DIST") or ROOT / "dist") / "AIPet-installed", program)
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
        subprocess.run([str(compiler), "/nologo", "/codepage:65001", "/utf8output", "/r:Microsoft.CSharp.dll", "/r:System.Core.dll",
                        f"/out:{program / 'EngineFlow.exe'}", str(ROOT / "tests" / "EngineFlow.cs")], check=True)
        with ThreadPoolExecutor(6) as pool:
            jobs = {}
            for index, test in enumerate((chat, processor, shared, conflict, crash, killed)):
                data = base / test.__name__ / "데이터"
                data.mkdir(parents=True)
                jobs[test.__name__] = pool.submit(test, program, data, 23000 + index * 100)
            for name, job in jobs.items():
                try:
                    job.result()
                    print("OK", name)
                except Exception:
                    failed += 1
                    print("FAIL", name)
                    traceback.print_exc(file=sys.stdout)
    return failed


if __name__ == "__main__":
    sys.exit(main())
