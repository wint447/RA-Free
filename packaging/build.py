"""Python 설치와 소스 폴더 없이 실행되는 AIPet 배포 폴더와 압축 파일을 만든다."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from urllib.request import urlopen
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# python.org가 3.12 휴대용 파일을 제공하는 마지막 버전과 공식 SPDX 문서의 해시
PYTHON = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
DIGEST = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
APP = ("ra_free", "migrations", "desktop_bridge.py", "main.py", "alembic.ini")
ALLOWED = {".py", ".sql", ".ini", ".mako"}


# 화면 소스보다 오래된 EXE를 담지 않는다.
def check_exe(root=ROOT):
    exe = root / "AIPet.exe"
    sources = [file for pattern in ("AIPet.cs", "Bubble.*", "Pet*", "Reader.xaml", "Review.xaml", "Settings.xaml", "Records.xaml")
               for file in (root / "desktop").glob(pattern)]
    if not exe.is_file() or any(file.stat().st_mtime > exe.stat().st_mtime for file in sources):
        raise SystemExit("AIPet.exe가 없거나 화면 소스보다 오래됐습니다. desktop\\build-aipet.ps1을 먼저 실행하세요.")
    return exe


# 공식 Python을 한 번만 받고 사용할 때마다 해시를 확인한다.
def fetch_python(cache):
    cache.mkdir(parents=True, exist_ok=True)
    file = cache / PYTHON.rpartition("/")[2]
    if not file.is_file():
        with urlopen(PYTHON, timeout=60) as response:
            file.write_bytes(response.read())
    if sha256(file.read_bytes()).hexdigest() != DIGEST:
        file.unlink()
        raise SystemExit("Python 파일의 해시가 다릅니다. 다시 실행해 새로 받으세요.")
    return file


# 허용한 형식의 엔진 파일만 복사한다. .env, DB, 로그, 개인 스킨은 대상에 없다.
def copy_app(target, root=ROOT):
    for name in APP:
        source = root / name
        files = [source] if source.is_file() else [f for f in source.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
        for file in files:
            if file.suffix not in ALLOWED:
                raise SystemExit(f"배포 대상이 아닌 파일이 있습니다: {file.relative_to(root)}")
            place = target / file.relative_to(root)
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, place)


# 실행에 필요한 파일을 새 폴더에 모으고 첫 실행이 느리지 않게 미리 컴파일한다.
def assemble(target, mode, cache):
    exe = check_exe()
    with zipfile.ZipFile(fetch_python(cache)) as archive:
        archive.extractall(target / "runtime")
    # 등록된 다른 Python이나 PYTHONPATH가 섞이지 않게 찾을 위치를 고정한다.
    (target / "runtime" / "python312._pth").write_text("python312.zip\n.\n..\\lib\n..\\app\n", encoding="ascii")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-deps",
                    "--require-hashes", "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.12",
                    "--implementation", "cp", "--no-compile", "--target", str(target / "lib"),
                    "-r", str(HERE / "requirements.txt")], check=True)
    shutil.rmtree(target / "lib" / "bin", ignore_errors=True)
    copy_app(target / "app")
    shutil.copyfile(exe, target / "AIPet.exe")
    shutil.copyfile(HERE / "사용방법.txt", target / "사용방법.txt")
    (target / "AIPet.mode").write_text(mode, encoding="ascii")
    # 폴더를 옮기거나 압축을 풀어 시각이 바뀌어도 컴파일 결과를 그대로 쓴다.
    subprocess.run([str(target / "runtime" / "python.exe"), "-m", "compileall", "-q", "-j", "0",
                    "--invalidation-mode", "unchecked-hash", "-s", str(target), str(target / "lib"), str(target / "app")], check=True)


# 포함한 Python만으로 DB 생성과 백업, 문서 추출용 라이브러리를 확인한다.
def verify(target):
    code = ("import json,sys,pypdf,httpx;from ra_free import paths;from ra_free.database import initialize,backup;"
            "initialize();print(json.dumps([paths.PACKAGED,str(backup()),[p for p in sys.path]]))")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        env = dict(os.environ, RA_DATA_DIR=str(Path(folder) / "data"))
        job = subprocess.run([str(target / "runtime" / "python.exe"), "-B", "-X", "utf8", "-c", code], cwd=target / "app",
                             env=env, capture_output=True, timeout=60)
        if job.returncode:
            raise SystemExit("배포 폴더 확인 실패\n" + job.stderr.decode("utf8", "replace")[-1500:])
        packaged, saved, places = json.loads(job.stdout)
        outside = [p for p in places if p and not Path(p).resolve().is_relative_to(target.resolve())]
        if not packaged or not Path(saved).is_relative_to(folder) or outside:
            raise SystemExit(f"배포 폴더가 외부 파일을 사용합니다: {outside}")


# 이전 배포 폴더의 사용자 data는 새 폴더로 옮긴 뒤 나머지만 지운다.
def replace(fresh, target):
    old = target.with_name(target.name + ".old")
    if old.exists():
        raise SystemExit(f"이전 작업이 끝나지 않았습니다. 확인 후 정리하세요: {old}")
    if target.exists():
        try:
            target.rename(old)
        except OSError:
            raise SystemExit("배포 폴더를 사용하는 중입니다. 그 폴더의 AIPet을 종료한 뒤 다시 실행하세요.") from None
    fresh.rename(target)
    if (old / "data").is_dir():
        (old / "data").rename(target / "data")
    if old.exists():
        shutil.rmtree(old)


# 한 폴더 아래에 풀리도록 묶는다. 사용자 data가 섞이기 전에 호출한다.
def archive(folder, file, name):
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for item in sorted(folder.rglob("*")):
            if item.is_file():
                out.write(item, Path(name) / item.relative_to(folder))


# 배포 종류를 받아 임시 폴더에서 완성하고 검사를 통과한 결과만 dist에 놓는다.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("portable", "installed"), default="portable")
    mode = parser.parse_args().mode
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]["version"]
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    name = "AIPet-" + mode
    with tempfile.TemporaryDirectory(dir=dist, prefix="work-", ignore_cleanup_errors=True) as work:
        fresh = Path(work) / name
        fresh.mkdir()
        assemble(fresh, mode, ROOT / "build" / "cache")
        verify(fresh)
        package = Path(work) / f"AIPet-{version}-{mode}.zip"
        archive(fresh, package, "AIPet")
        size = sum(f.stat().st_size for f in fresh.rglob("*") if f.is_file())
        digest = sha256(package.read_bytes()).hexdigest()
        packed = package.stat().st_size
        replace(fresh, dist / name)
        os.replace(package, dist / package.name)
    print(f"폴더    {dist / name}  ({size / 1e6:.0f} MB)")
    print(f"압축    {dist / package.name}  ({packed / 1e6:.0f} MB)")
    print(f"SHA-256 {digest}")


if __name__ == "__main__":
    main()
