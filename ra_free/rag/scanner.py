"""색인할 수 있는 텍스트 파일을 고르고 줄 번호가 있는 조각으로 나눈다."""
from dataclasses import dataclass
from fnmatch import fnmatch
import os
from pathlib import Path
import re

from ..core.token_manager import count_tokens
from .documents import FORMATS, MAX_FILE

EXTENSIONS = set("""py pyi cs js jsx ts tsx java kt c h cpp hpp go rs rb php swift sql ps1 sh bat
    html css scss vue svelte xml xaml csproj sln json toml ini cfg yml yaml md rst txt""".split())
EXTENSIONS.update(ext[1:] for ext in FORMATS)
SKIP_DIRS = {"data", "logs", "backup", "backups", "node_modules", "__pycache__", "venv", "env", "dist", "build", "bin", "obj", "target"}
# 비밀정보가 들어 있을 가능성이 높은 파일은 확장자와 관계없이 제외한다.
SECRETS = ("*.env", "*.env.*", "*secret*", "*credential*", "*password*", "id_rsa*", "*private*key*",
           "*token*.json", "*token*.txt", "service-account*.json", "appsettings*.json", "application*.properties")
SKIP_FILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "*.min.js", "*.min.css")
MAX_BYTES = 512 * 1024
MAX_FILES = 3000
MAX_TOTAL = 20 * 1024 * 1024
CHUNK_TOKENS = 340
CHUNK_LINES = 40
BOUNDARY = re.compile(r"\s*(?:async def |def |class |@|#{1,6} |//|public |private |protected |internal |"
                      r"static |export |function |interface |CREATE )")


# 변경 여부를 판단할 파일의 상대 경로와 상태를 담는다.
@dataclass(frozen=True)
class Entry:
    path: str
    size: int
    mtime: int


# 프로젝트 루트의 제외 규칙 중 이름과 경로 패턴을 읽는다.
def load_rules(root):
    rules = []
    for name in (".gitignore", ".raignore"):
        file = root / name
        if file.is_file() and safe_path(root, file):
            for line in file.read_text("utf-8-sig", errors="replace").splitlines():
                line = line.strip()
                if line and line[0] not in "#!":
                    rules.append((line.strip("/").removeprefix("**/"), line.endswith("/"),
                                  "/" in line.rstrip("/").removeprefix("**/")))
    return rules


# 파일이나 폴더가 프로젝트의 제외 규칙에 해당하는지 확인한다.
def ignored(rules, path, name, folder):
    return any((folder or not only) and fnmatch((path if anchored else name).lower(), pattern.lower())
               for pattern, only, anchored in rules)


# 링크와 Windows 정션, 루트 밖으로 해석되는 경로를 제외한다.
def safe_path(root, file):
    return (not file.is_symlink() and not file.is_junction()
            and file.resolve(strict=True) == file.absolute()
            and file.absolute().is_relative_to(root.absolute()))


# 설정 파일에서 값이 들어 있는 인증 항목을 찾으면 파일 전체를 제외한다.
CREDENTIAL = re.compile(
    r"""(?im)(?:^|[,{])\s*["']?[\w.-]*(?:password|passwd|secret|api[_-]?key|token|connectionstring)["']?\s*[:=]\s*["']?[^\s"'#;]"""
)


# 색인과 파일 도구가 같은 기준으로 인증 정보가 든 설정 파일을 막는다.
def blocked(path, text):
    return (Path(path).suffix.lower() in {".json", ".ini", ".cfg", ".toml", ".yaml", ".yml", ".xml", ".txt"}
            and CREDENTIAL.search(text) is not None)


# 링크를 따라가지 않고 허용된 소스와 문서만 찾으며 한도 초과 여부를 함께 반환한다.
def byte_limit(path):
    return MAX_FILE if Path(path).suffix.lower() in FORMATS else MAX_BYTES


def scan(root, failures=None, *, excluded=None, check=None, allow_empty=None):
    root = Path(root)
    failures = [] if failures is None else failures

    def skip(path, reason):
        if excluded is not None:
            excluded.append(f"{path} ({reason})")

    def report(exc):
        name = Path(exc.filename or root).relative_to(root).as_posix()
        failures.append(f"{name} (폴더 읽기 실패)")

    rules = load_rules(root)
    found, total = [], 0
    for folder, dirs, files in os.walk(root, onerror=report):
        if check:
            check()
        base = Path(folder).relative_to(root).as_posix()
        prefix = "" if base == "." else base + "/"
        allowed = []
        for d in sorted(dirs):
            if d.startswith(".") or d.lower() in SKIP_DIRS or ignored(rules, prefix + d, d, True):
                skip(prefix + d + "/", "폴더 제외 규칙")
                continue
            try:
                if safe_path(root, Path(folder) / d):
                    allowed.append(d)
                else:
                    skip(prefix + d + "/", "외부 경로 또는 링크")
            except (OSError, RuntimeError):
                failures.append(prefix + d + " (경로 확인 실패)")
        dirs[:] = allowed
        for name in sorted(files):
            low = name.lower()
            if low.startswith((".", "~$", "~lock.")) or any(fnmatch(low, p) for p in SECRETS):
                skip(prefix + name, "숨김 또는 인증 파일")
                continue
            if "." not in low or low.rpartition(".")[2] not in EXTENSIONS:
                skip(prefix + name, "지원하지 않는 형식")
                continue
            if any(fnmatch(low, p) for p in SKIP_FILES) or ignored(rules, prefix + name, name, False):
                skip(prefix + name, "파일 제외 규칙")
                continue
            file = Path(folder) / name
            try:
                if not safe_path(root, file):
                    skip(prefix + name, "외부 경로 또는 링크")
                    continue
                info = file.stat()
            except (OSError, RuntimeError):
                failures.append(prefix + name + " (파일 정보 확인 실패)")
                continue
            if info.st_size > byte_limit(file) or (not info.st_size and prefix + name != allow_empty):
                skip(prefix + name, "빈 파일 또는 크기 초과")
                continue
            if len(found) >= MAX_FILES or total + info.st_size > MAX_TOTAL:
                return found, True
            total += info.st_size
            found.append(Entry(prefix + name, info.st_size, info.st_mtime_ns))
    return found, False


# UTF-8, UTF-16, 한국어 Windows 인코딩을 순서대로 시도하고 바이너리는 제외한다.
def read_text(file):
    return decode(file.read_bytes())


def decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if b"\0" in data:
        return None
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return None


# 함수나 제목 경계를 우선해 겹치지 않는 조각과 시작·끝 줄 번호를 만든다.
def split(text):
    chunks, lines, used = [], [], 0

    # 앞뒤 빈 줄을 제외하고 내용이 있는 조각만 확정한다.
    def flush():
        body = [i for i, (_, part) in enumerate(lines) if part.strip()]
        if body:
            kept = lines[body[0]:body[-1] + 1]
            chunks.append((kept[0][0], kept[-1][0], "\n".join(part for _, part in kept)))

    for number, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        # 압축된 긴 줄은 같은 줄 번호로 나눠 한 조각이 예산을 독차지하지 않게 한다.
        for part in [line[i:i+400] for i in range(0, len(line), 400)] or [""]:
            size = count_tokens(part) + 1
            boundary = used >= CHUNK_TOKENS // 2 and BOUNDARY.match(part)
            if lines and (boundary or used + size > CHUNK_TOKENS or len(lines) >= CHUNK_LINES):
                # 함수 바로 위의 주석과 데코레이터는 함수와 같은 조각에 둔다.
                carry = []
                while (boundary and len(carry) < 3 and len(lines) > 1
                       and re.match(r"\s*(?:#|//|@)", lines[-1][1])):
                    carry.insert(0, lines.pop())
                flush()
                lines = carry
                used = sum(count_tokens(x) + 1 for _, x in lines)
            lines.append((number, part))
            used += size
    # 한두 줄만 남은 끝부분은 앞 조각에 합친다.
    if chunks and used < 40 and lines and lines[0][0] == chunks[-1][1] + 1:
        first, _, body = chunks.pop()
        lines[:0] = [(first, body)]
    flush()
    return chunks
