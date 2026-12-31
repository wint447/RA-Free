"""Python 설치와 소스 폴더 없이 실행되는 AIPet 배포 폴더와 압축 파일 또는 설치 파일을 만든다."""
import argparse
from hashlib import sha256
import json
import os
import re
from io import BufferedReader, RawIOBase
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
from urllib.request import Request, urlopen
import zipfile
from uuid import uuid4

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# python.org가 3.12 휴대용 파일을 제공하는 마지막 버전과 공식 SPDX 문서의 해시
PYTHON = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
DIGEST = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
# 서명된 공식 설치본과 대조한 엔진 버전. NVIDIA 전용 파일은 빼고 여러 그래픽카드가 함께 쓰는 Vulkan만 담는다.
ENGINE = "https://github.com/ollama/ollama/releases/download/v0.40.26/ollama-windows-amd64.zip"
APP = ("ra_free", "migrations", "desktop_bridge.py", "main.py", "alembic.ini")
ALLOWED = {".py", ".sql", ".ini", ".mako"}
# 배포 조건을 확인한 사용권. 새 사용권은 조건을 읽은 뒤 추가한다.
LICENSES = {"MIT", "BSD-3-Clause", "MPL-2.0", "PSF-2.0"}
ENGINE_NOTICES = "ollama/lib/ollama/"
MINGW = "licenses/MinGW-w64-runtime.txt"
LLAMA = (ENGINE_NOTICES + "LLAMA_CPP_LICENSE", ENGINE_NOTICES + "LLAMA_CPP_VENDORS_LICENSE", ENGINE_NOTICES + "CPP_HTTPLIB_LICENSE", MINGW)
BINARIES = ((r"ollama\.exe", ("ollama/LICENSE.txt", ENGINE_NOTICES + "GO_LICENSE", MINGW)),
            (r"lib/ollama/(ggml[\w-]*|libllama[\w-]*|libmtmd|llama-server|vulkan/ggml-vulkan)\.(dll|exe)", LLAMA),
            (r"lib/ollama/libc\+\+\.dll", ("licenses/LLVM-libcxx.txt", MINGW)),
            (r"lib/ollama/libunwind\.dll", ("licenses/LLVM-libunwind.txt", MINGW)),
            (r"lib/ollama/libomp\.dll", ("licenses/LLVM-openmp.txt", MINGW)),
            (r"lib/ollama/vulkan/(msvcp140|vcruntime140|vcruntime140_1)\.dll", ("COMPONENTS.txt",)))


# 화면 소스보다 오래된 EXE를 담지 않는다.
def check_exe(root=ROOT):
    exe = root / "AIPet.exe"
    sources = [file for pattern in ("AIPet.cs", "Bubble.*", "Pet*", "Reader.xaml", "Review.xaml", "Settings.xaml", "Records.xaml")
               for file in (root / "desktop").glob(pattern)]
    sources.extend(p for p in (root / "packaging/AIPet.ico", root / "pyproject.toml") if p.exists())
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


# 1.8GB 압축 파일을 전부 받지 않고 필요한 부분만 읽는다.
class RemoteFile(RawIOBase):
    # 전체 크기와 실제 다운로드 주소를 확인한다.
    def __init__(self, url):
        with urlopen(Request(url, headers={"Range": "bytes=0-0"}), timeout=60) as response:
            self.url, self.size, self.place = response.url, int(response.headers["Content-Range"].rpartition("/")[2]), 0

    # 압축 파일 목록을 읽을 수 있게 위치 이동을 지원한다.
    def seekable(self):
        return True

    # 읽기 전용 파일임을 알린다.
    def readable(self):
        return True

    # 현재 읽을 위치를 반환한다.
    def tell(self):
        return self.place

    # 처음, 현재 또는 끝을 기준으로 위치를 옮긴다.
    def seek(self, offset, whence=0):
        self.place = offset + (0, self.place, self.size)[whence]
        return self.place

    # 요청한 구간만 내려받는다.
    def readinto(self, buffer):
        if self.place >= self.size:
            return 0
        last = min(self.size, self.place + len(buffer)) - 1
        with urlopen(Request(self.url, headers={"Range": f"bytes={self.place}-{last}"}), timeout=60) as response:
            data = response.read(len(buffer))
        buffer[:len(data)] = data
        self.place += len(data)
        return len(data)


# 목록에 있는 엔진 파일만 받아 두고 담을 때마다 해시를 확인한다.
def copy_engine(target, cache):
    rows = [line.split("  ", 1) for line in (HERE / "ollama.files").read_text(encoding="ascii").splitlines()]
    store = cache / ENGINE.split("/")[-2].replace("v", "ollama-")
    if any(not (store / name).is_file() for _, name in rows):
        with zipfile.ZipFile(BufferedReader(RemoteFile(ENGINE), 1 << 22)) as remote:
            for _, name in rows:
                place = store / name
                place.parent.mkdir(parents=True, exist_ok=True)
                fresh = place.with_name(f"{place.name}.{os.getpid()}")
                fresh.write_bytes(remote.read(name))
                os.replace(fresh, place)
    for digest, name in rows:
        data = (store / name).read_bytes()
        if sha256(data).hexdigest() != digest:
            (store / name).unlink()
            raise SystemExit(f"Ollama 파일의 해시가 다릅니다. 다시 실행해 새로 받으세요: {name}")
        place = target / name
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_bytes(data)
    shutil.copyfile(HERE / "licenses" / "Ollama.txt", target / "LICENSE.txt")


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
    copy_engine(target / "ollama", cache)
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
def archive(folder, file, name, level=9):
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, compresslevel=level) as out:
        for item in sorted(folder.rglob("*")):
            if item.is_file():
                out.write(item, Path(name) / item.relative_to(folder))


# 이 PC의 사용자 폴더, 프로젝트 경로와 .env의 비밀값을 모은다. 값은 화면에 표시하지 않는다.
def private_marks(root=ROOT):
    marks = {"사용자 폴더": str(Path.home()), "프로젝트 경로": str(ROOT)}
    if (root / ".env").is_file():
        for line in (root / ".env").read_text("utf8", errors="replace").splitlines():
            name, _, value = line.partition("=")
            value = value.strip().strip("'\"")
            if len(value) >= 8 and re.search("KEY|PASS|TOKEN|SECRET", name.upper()) and not name.lstrip().startswith("#"):
                marks[name.strip()] = value
    return [(name, text.encode(code)) for name, value in marks.items()
            for text in {value, value.replace("\\", "/"), value.replace("\\", "\\\\")} for code in ("utf8", "utf-16-le")]


# 파일 안에 개인 경로나 비밀값이 있으면 종류만 알리고 중단한다.
def check_private(data, name, marks):
    for kind, mark in marks:
        if mark in data:
            raise SystemExit(f"{kind}이(가) 배포 파일에 있습니다: {name}")


# 배포 ZIP을 다시 열어 파일명, 민감한 설정, 원본과의 일치 여부를 검사한다.
def audit(package, folder):
    expected = {"AIPet/" + p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file()}
    secrets = re.compile(rb"""(?im)^\s*['"]?(?:[a-z0-9_]*api_key|db_password|postgres_password|access_token)['"]?\s*[:=]\s*['"]?[a-z0-9_./+=!-]{8,}['"]?\s*$""")
    marks = private_marks()
    with zipfile.ZipFile(package) as bundle:
        names = bundle.namelist()
        if len(names) != len(set(n.casefold() for n in names)) or set(names) != set(expected):
            raise SystemExit("배포 파일 목록이 일치하지 않습니다.")
        for name in names:
            path = Path(name.lower())
            if (path.name.startswith(".env") or path.suffix in {".db", ".sqlite", ".sqlite3", ".log", ".bak", ".key"}
                    or (path.suffix == ".pem" and path.as_posix() != "aipet/lib/certifi/cacert.pem")
                    or path.name.endswith((".db-wal", ".db-shm", ".log.1"))
                    or path.name == "aipet.png" or set(path.parts) & {"logs", "skins", "backups"}
                    or path.parts[1] == "data"):
                raise SystemExit(f"개인 파일이 배포 대상에 있습니다: {name}")
            data = bundle.read(name)
            check_private(data, name, marks)
            if re.search(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----", data) and path.suffix == ".pem":
                raise SystemExit(f"개인 키가 포함된 파일입니다: {name}")
            if data != expected[name].read_bytes():
                raise SystemExit(f"압축 전후 내용이 다릅니다: {name}")
            if path.suffix in {".ini", ".py", ".txt", ".toml", ".json", ".yaml", ".yml"} and secrets.search(data):
                raise SystemExit(f"인증 정보로 보이는 설정이 있습니다: {name}")


# 엔진 파일마다 해당하는 고지문을 찾는다. 새 파일이 늘면 사용권을 확인하기 전까지 빌드를 멈춘다.
def notice(name):
    for pattern, files in BINARIES:
        if re.fullmatch(pattern, name):
            return files
    raise SystemExit(f"사용권을 확인하지 않은 엔진 파일입니다: {name}")


# 패키지에 적힌 사용권을 읽고 고지문이 함께 있는지 확인한다.
def package_license(info):
    meta = (info / "METADATA").read_text("utf8").partition("\n\n")[0]
    found = re.search(r"(?m)^License-Expression: (.+)$", meta) or re.search(r"(?m)^License: (.+)$", meta)
    name = found[1].strip() if found else "표시 없음"
    if name not in LICENSES or not any(re.search("licen|copying|notice", f.name, re.I) for f in info.rglob("*") if f.is_file()):
        raise SystemExit(f"사용권을 확인하지 않은 패키지입니다: {info.name} ({name})")
    return name


# 구성품 버전, 공식 원본, 사용권과 고지문 경로를 함께 남긴다.
def inventory(folder, version):
    shutil.copytree(HERE / "licenses", folder / "licenses", ignore=shutil.ignore_patterns("Ollama.txt"))
    rows = [line.split("  ", 1) for line in (HERE / "ollama.files").read_text("ascii").splitlines()]
    engine = [(digest, name, notice(name)) for digest, name in rows if name.endswith((".dll", ".exe"))]
    python = ["runtime/LICENSE.txt", "licenses/Python-third-party.txt", "licenses/HACL.txt"]
    for name in {*python, *(file for *_, files in engine for file in files)} - {"COMPONENTS.txt"}:
        if not (folder / name).is_file():
            raise SystemExit(f"필수 고지문 누락: {name}")
    lines = [f"AIPet {version} 구성품과 사용권", "", f"Python: {PYTHON}", f"  SHA-256 {DIGEST}", *("  " + name for name in python),
             f"Ollama: {ENGINE}", "  아래 '엔진 파일'의 고지문을 따릅니다.", "", "[Python 패키지] 원본은 https://pypi.org, 고지문은 lib 안의 각 dist-info 폴더"]
    licenses = {re.sub("[-_.]+", "-", info.name.split("-")[0]).lower(): package_license(info) for info in (folder / "lib").glob("*.dist-info")}
    for line in (HERE / "requirements.txt").read_text("utf8").splitlines():
        if "==" in line:
            name = re.sub("[-_.]+", "-", line.partition("==")[0]).lower()
            if name not in licenses:
                raise SystemExit(f"패키지 고지문 누락: {name}")
            lines.append(f"{line.split(' ')[0]} | {licenses.pop(name)} | {line.rpartition('sha256:')[2]}")
    if licenses:
        raise SystemExit(f"목록에 없는 패키지가 있습니다: {', '.join(licenses)}")
    lines += ["certifi는 MPL-2.0이며 소스 전체를 수정하지 않고 담았습니다.", "", "[엔진 파일] 이름 | 고지문 | SHA-256"]
    lines += [f"{name} | {', '.join(files)} | {digest}" for digest, name, files in engine]
    lines += ["", (HERE / "microsoft-runtime.txt").read_text("utf8")]
    (folder / "COMPONENTS.txt").write_text("\n".join(lines), encoding="utf8")


# Windows에 포함된 컴파일러로 설치 화면을 만든다. payload를 주면 설치용, 없으면 제거용이다.
def compile_setup(target, version, work, payload=None):
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319"
    names = ("WPF\\WindowsBase.dll", "WPF\\PresentationCore.dll", "WPF\\PresentationFramework.dll", "System.Xaml.dll",
             "System.Windows.Forms.dll", "System.Web.Extensions.dll", "System.IO.Compression.dll", "System.IO.Compression.FileSystem.dll")
    resources = {"Setup.xaml": HERE / "Setup.xaml", "version": work / "version"}
    resources["version"].write_text(version, encoding="ascii")
    if payload:
        resources |= {"payload": payload, "digest": work / "digest"}
        resources["digest"].write_text(sha256(payload.read_bytes()).hexdigest(), encoding="ascii")
    info = work / "Version.cs"
    info.write_text(f'[assembly:System.Reflection.AssemblyVersion("{version}.0")]', encoding="ascii")
    job = subprocess.run([str(framework / "csc.exe"), f"/win32icon:{HERE / 'AIPet.ico'}", "/nologo", "/utf8output", "/target:winexe", "/optimize+", "/codepage:65001", f"/out:{target}",
                          *(f"/reference:{framework / name}" for name in names),
                          *(f"/resource:{file},{name}" for name, file in resources.items()), str(HERE / "Setup.cs"), str(info)], capture_output=True)
    if job.returncode:
        raise SystemExit("설치 프로그램 빌드 실패\n" + job.stdout.decode("utf8", "replace"))


def publish(package, dist, digest):
    """Windows 임시 폴더의 전용 권한이 따라오지 않도록 배포 위치에서 새 파일을 만든다."""
    target = dist / package.name
    staging = dist / f".publish-{uuid4().hex}.tmp"
    output = staging.open("xb")
    try:
        with output, package.open("rb") as source:
            shutil.copyfileobj(source, output)
        if sha256(staging.read_bytes()).hexdigest() != digest:
            raise SystemExit("배포 사본의 SHA-256이 일치하지 않습니다.")
        os.replace(staging, target)
    finally:
        staging.unlink(missing_ok=True)


def release_info(folder, version, size, digest):
    """검증된 설치 파일을 게시한 다음에만 버전 목록을 원자적으로 교체한다."""
    notes = (HERE / "release-notes.txt").read_text(encoding="utf8").strip()
    if not notes or len(notes) > 2000:
        raise SystemExit("배포 변경 사항은 1~2000자로 입력하세요.")
    data = dict(product="AIPet", version=version, size=size, sha256=digest, notes=notes)
    temp = folder / f".release-{uuid4().hex}.tmp"
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
        os.replace(temp, folder / "release.json")
    finally:
        temp.unlink(missing_ok=True)


# 배포 종류를 받아 임시 폴더에서 완성하고 검사를 통과한 결과만 dist에 놓는다.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("portable", "installed"), default="portable")
    mode = parser.parse_args().mode
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]["version"]
    dist = Path(os.getenv("AIPET_DIST") or ROOT / "dist").resolve()
    dist.mkdir(exist_ok=True)
    name = "AIPet-" + mode
    with tempfile.TemporaryDirectory(dir=dist, prefix="work-", ignore_cleanup_errors=True) as work:
        fresh = Path(work) / name
        fresh.mkdir()
        assemble(fresh, mode, ROOT / "build" / "cache")
        verify(fresh)
        package = Path(work) / f"AIPet-{version}-{mode}.zip"
        if mode == "installed":
            compile_setup(fresh / "AIPet-Uninstall.exe", version, Path(work))
        inventory(fresh, version)
        archive(fresh, package, "AIPet")
        audit(package, fresh)
        if mode == "installed":
            payload, package = package, Path(work) / f"AIPet-Setup-{version}.exe"
            compile_setup(package, version, Path(work), payload)
            check_private(package.read_bytes(), package.name, private_marks())
        size = sum(f.stat().st_size for f in fresh.rglob("*") if f.is_file())
        digest = sha256(package.read_bytes()).hexdigest()
        packed = package.stat().st_size
        replace(fresh, dist / name)
        publish(package, dist, digest)
        (dist / (package.name + ".sha256")).write_text(f"{digest}  {package.name}\n", encoding="ascii")
        if mode == "installed":
            release_info(dist, version, packed, digest)
    print(f"폴더    {dist / name}  ({size / 1e6:.0f} MB)")
    print(f"파일    {dist / package.name}  ({packed / 1e6:.0f} MB)")
    print(f"SHA-256 {digest}")


if __name__ == "__main__":
    main()
