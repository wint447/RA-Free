"""선택한 프로젝트 안에서만 동작하는 읽기 전용 파일 도구."""
from pathlib import Path
from fnmatch import fnmatch
from hashlib import sha256
import json
import re
from types import SimpleNamespace

from ..rag import documents
from ..rag.index import project_root
from ..rag.scanner import blocked, decode, scan, safe_path
from ..rag.search import find
from ..rag.verification import read_verified
from .registry import Tool

MAX_ENTRIES = 60
MAX_LINES = 400
# "main.py 10~20줄", "main.py의 10줄부터 20줄", "main.py 10줄"처럼 파일과 줄을 함께 지정한 표현
RANGE = re.compile(r"([\w./\\-]+\.[A-Za-z][A-Za-z0-9]{0,9})\s*(?:파일)?\s*(?:의|에서)?\s*(\d{1,7})\s*(?:번\s*째\s*)?(?:줄\s*)?"
                   r"(?:(?:~|-|부터|에서)\s*(\d{1,7})\s*(?:번\s*째\s*)?)?줄")


# 프로젝트 루트와 현재 읽을 수 있는 파일을 매번 다시 확인한다.
def files(scope):
    root = project_root(scope.path, scope.project_id)
    if not root.is_dir() or not safe_path(root, root):
        raise ValueError("프로젝트 폴더를 찾을 수 없습니다.")
    found, truncated = scan(root, check=scope.check)
    return root, found, truncated


# 모델이 쓴 경로를 프로젝트 기준 경로로 맞추고 바깥을 가리키는 표현은 거절한다.
def relative(text):
    path = text.strip().replace("\\", "/").removeprefix("./").strip("/") if text.strip() not in (".", "./") else ""
    if text.strip().startswith(("/", "\\")) or ":" in path or ".." in path.split("/"):
        raise ValueError("프로젝트 안의 상대 경로만 사용할 수 있습니다.")
    return path


# 남은 입력 공간에 들어가는 만큼만 항목을 담는다.
def fit(items, scope, reserve=130):
    room, kept = scope.room - reserve, []
    for item in items:
        room -= scope.count(json.dumps(item, ensure_ascii=False)) + 2
        if room < 0:
            break
        kept.append(item)
    return kept


# 폴더 안의 항목을 보여주거나 이름으로 프로젝트 전체의 파일을 찾는다.
def find_files(args, scope):
    folder, name = relative(args.get("folder", "")), args.get("name", "").strip().lower()
    _, found, truncated = files(scope)
    prefix = folder.lower() + "/" if folder else ""
    inside = [e for e in found if e.path.lower().startswith(prefix)]
    if folder and not inside and name:
        # 모델이 폴더를 잘못 짐작해도 이름으로는 프로젝트 전체에서 찾는다.
        prefix, inside = "", found
    if folder and not inside:
        raise ValueError("해당 폴더가 없거나 읽을 수 있는 파일이 없습니다.")
    if name:
        # 별표가 없으면 이름 일부만 맞아도 찾는다.
        pattern = name if "*" in name or "?" in name else f"*{name}*"
        rows = [e.path for e in inside if fnmatch(e.path.lower().rpartition("/")[2], pattern)
                or "/" in name and fnmatch(e.path.lower(), pattern)]
    else:
        rows = list(dict.fromkeys(e.path[:len(prefix)] + rest.partition("/")[0] + ("/" if "/" in rest else "")
                                  for e in inside for rest in [e.path[len(prefix):]]))
        rows.sort(key=lambda path: (not path.endswith("/"), path.lower()))
    shown = fit(rows[:MAX_ENTRIES], scope)
    return dict(files=shown, total=len(rows), more=truncated or len(shown) < len(rows))


# 제외 규칙을 통과한 파일만 현재 디스크 내용으로 읽는다. 색인된 이전 내용은 쓰지 않는다.
def load(scope, wanted, *, exact=False):
    path = relative(wanted)
    root, found, _ = files(scope)
    names = {e.path.lower(): e.path for e in found}
    actual = names.get(path.lower())
    if not exact and actual is None and "/" not in path:
        same = [p for low, p in names.items() if low.rpartition("/")[2] == path.lower()]
        if len(same) > 1:
            raise ValueError("같은 이름의 파일이 여러 개입니다: " + ", ".join(same[:5]))
        actual = same[0] if same else None
    if actual is None:
        raise ValueError("파일이 없거나 읽기에서 제외된 파일입니다. find_files로 경로를 확인하세요.")
    _, data = read_verified(root, actual)
    if data is None:
        raise ValueError("파일을 읽을 수 없습니다.")
    suffix = (root / actual).suffix.lower()
    text = documents.extract(data, suffix) if suffix in documents.FORMATS else decode(data)
    if text is None or blocked(actual, text):
        raise ValueError("텍스트가 아니거나 인증 정보가 있어 읽지 않습니다.")
    lines = text.replace("\r\n", "\n").split("\n")
    # 파일 끝의 줄바꿈은 줄로 세지 않는다.
    return actual, sha256(data).hexdigest(), lines[:-1] if len(lines) > 1 and not lines[-1] else lines


# 지정한 줄 범위를 줄 번호와 함께 읽고 공간이 부족하면 어디까지 읽었는지 알린다.
def read_file(args, scope):
    start, end = args.get("start_line", 1), args.get("end_line")
    if end is not None and end < start:
        raise ValueError("끝 줄은 시작 줄보다 크거나 같아야 합니다.")
    path, digest, lines = load(scope, args["path"])
    if start > len(lines):
        raise ValueError(f"파일은 {len(lines)}줄까지 있습니다.")
    last = min(end or len(lines), len(lines), start + MAX_LINES - 1)
    # 압축된 긴 줄 하나가 공간을 모두 차지하지 않게 자른다.
    body = fit([f"{n}: {lines[n - 1][:400]}" for n in range(start, last + 1)], scope, 170)
    if not body:
        raise ValueError("남은 입력 공간이 부족해 읽을 수 없습니다.")
    stop = start + len(body) - 1
    number = scope.cite(path, start, stop, digest, "file")
    return dict(source=number, path=path, start_line=start, end_line=stop, total_lines=len(lines),
                more=stop < min(end or len(lines), len(lines)), content="\n".join(body))


# 질문이 파일과 줄을 지정했으면 모델의 판단을 기다리지 않고 그 줄을 먼저 읽는다. 해당하지 않으면 빈 목록이다.
def named(path, project_id, question, room, count):
    match = RANGE.search(question)
    if not match:
        return []
    start = int(match[2])
    end = int(match[3] or start)
    try:
        actual, digest, lines = load(SimpleNamespace(path=path, project_id=project_id, check=lambda: None), match[1])
    except (ValueError, OSError):
        return []
    body = []
    # 안내문과 파일 이름이 들어갈 자리를 남기고 공간에 맞는 줄까지만 담는다.
    room -= 200
    for line in lines[start - 1:min(end, start + MAX_LINES - 1)] if 0 < start <= end else []:
        room -= count(line[:400]) + 1
        if room < 0:
            break
        body.append(line[:400])
    if not body:
        return []
    return [dict(path=actual, sha256=digest, start_line=start, end_line=start + len(body) - 1,
                 content="\n".join(body), sources=["file"])]


# 기존 혼합 검색을 다시 쓰고, 검색한 뒤 바뀐 파일의 조각은 결과에서 뺀다.
def search_files(args, scope):
    root = project_root(scope.path, scope.project_id)
    rows, state = [], {}
    for row in find(scope.path, scope.project_id, args["query"], limit=3):
        scope.check()
        if row["path"] not in state:
            _, data = read_verified(root, row["path"])
            state[row["path"]] = data is not None and sha256(data).hexdigest() == row["sha256"]
        if state[row["path"]]:
            rows.append(row)
    result = []
    for row, _ in zip(rows, fit([dict(path=r["path"], content=r["content"], pad="0" * 60) for r in rows], scope)):
        methods = row.get("sources", [])
        method = "hybrid" if len(methods) > 1 else methods[0] if methods else "keyword"
        number = scope.cite(row["path"], row["start_line"], row["end_line"], row["sha256"], method)
        result.append(dict(source=number, path=row["path"], start_line=row["start_line"],
                           end_line=row["end_line"], content=row["content"]))
    return dict(results=result, more=len(result) < len(rows))


# 기존 파일의 지정 줄만 교체한 단일 비교 블록을 만든다. 디스크에는 쓰지 않는다.
def preview_edit(args, scope):
    if scope.edit_range is not None:
        target, start, end = scope.edit_range
        if start != args["start_line"] or end != args["end_line"]:
            raise ValueError(f"질문에 지정한 {target} 범위만 사용하세요. start_line={start}, end_line={end}")
        # 모델이 선택한 다른 폴더의 동명 파일로 바뀌지 않도록 사용자 경로로만 연다.
        path, digest, lines = load(scope, target)
        if relative(args["path"]).casefold() not in (relative(target).casefold(), path.casefold()):
            raise ValueError(f"질문에 지정한 {target} 파일만 사용하세요.")
    else:
        path, digest, lines = load(scope, args["path"])
    new, diff = compare_lines(path, lines, args)
    return dict(path=path, sha256=digest, removed=args["end_line"] - args["start_line"] + 1,
                added=len(new), diff=diff)


# 저장 직전에도 같은 규칙으로 교체할 줄과 승인 화면의 비교 내용을 재구성한다.
def compare_lines(path, lines, args):
    if Path(path).suffix.lower() in documents.FORMATS:
        raise ValueError("일반 텍스트 파일만 비교할 수 있습니다.")
    start, end = args["start_line"], args["end_line"]
    if not start <= end <= len(lines) or end - start >= 200:
        raise ValueError("파일 안에서 최대 200줄을 지정하세요.")
    text = args["replacement"].replace("\r\n", "\n")
    new = text.removesuffix("\n").split("\n") if text else []
    old = lines[start - 1:end]
    # 한 줄 교체나 동일한 줄을 하나로 줄일 때 모델이 선행 공백을 생략하면 원본의 탭과 공백을 유지한다.
    if len(new) == 1 and len(set(old)) == 1 and new[0] and not new[0][0].isspace():
        new[0] = old[0][:len(old[0]) - len(old[0].lstrip(" \t"))] + new[0]
    if old == new:
        raise ValueError("원본과 같습니다.")
    if len(new) > 200 or any(ord(c) < 32 and c not in "\n\t" for c in text):
        raise ValueError("교체할 텍스트와 줄 수를 확인하세요.")
    if blocked(path, "\n".join(lines[:start-1] + new + lines[end:])):
        raise ValueError("인증 정보가 포함된 변경안은 표시하지 않습니다.")
    # 삭제 후 줄 수가 0이면 직전 줄 번호를 사용한다.
    diff = "\n".join([f"--- a/{path}", f"+++ b/{path}",
                      f"@@ -{start},{len(old)} +{start if new else start-1},{len(new)} @@",
                      *("-" + line for line in old), *("+" + line for line in new)])
    return new, diff


TEXT, NUMBER, FLAG = dict(type="string"), dict(type="integer"), dict(type="boolean")
FILE_TOOLS = (
    Tool("preview_edit", "변경 미리보기", "기존 파일의 지정 줄을 교체한 Diff를 표시한다. 저장하지 않는다.",
         dict(type="object", required=["path", "start_line", "end_line", "replacement"], properties=dict(
             path=dict(type="string", minLength=1, maxLength=300),
             start_line=dict(type="integer", minimum=1), end_line=dict(type="integer", minimum=1),
             replacement=dict(type="string", description="줄 번호 없이 원본의 들여쓰기 공백까지 포함한 교체 내용. 빈 문자열은 삭제", maxLength=12000))),
         dict(type="object", required=["path", "sha256", "removed", "added", "diff"],
              properties=dict(path=TEXT, sha256=TEXT, removed=NUMBER, added=NUMBER, diff=dict(type="string", maxLength=50000))),
         preview_edit, lambda a, r: f"{r['path']}  -{r['removed']} +{r['added']}  (저장 안 함)", "read"),
    Tool("find_files", "파일 찾기", "선택한 프로젝트의 폴더 내용을 보거나 파일 이름으로 경로를 찾는다. 파일 내용은 찾지 않는다.",
         dict(type="object", properties=dict(
             folder=dict(type="string", description="볼 폴더. 모르면 생략", maxLength=300),
             name=dict(type="string", description="파일 이름 일부 또는 *.py 같은 형식", maxLength=100))),
         dict(type="object", required=["files", "total", "more"], properties=dict(
             files=dict(type="array", items=TEXT), total=NUMBER, more=FLAG)),
         find_files, lambda args, result: f"{args.get('folder') or '/'} {args.get('name', '')}".strip()
         + f"  {result['total']}개", "read"),
    Tool("read_file", "파일 읽기", "선택한 프로젝트의 파일을 줄 번호와 함께 읽는다. 파일 이름이나 줄이 나온 질문에 사용한다.",
         dict(type="object", required=["path"], properties=dict(
             path=dict(type="string", description="파일 경로. 폴더를 모르면 파일 이름만", minLength=1, maxLength=300),
             start_line=dict(type="integer", description="시작 줄. 생략하면 1", minimum=1, maximum=10**7),
             end_line=dict(type="integer", description="끝 줄. 생략하면 가능한 만큼", minimum=1, maximum=10**7))),
         dict(type="object", required=["source", "path", "start_line", "end_line", "total_lines", "more", "content"],
              properties=dict(source=NUMBER, path=TEXT, start_line=NUMBER, end_line=NUMBER, total_lines=NUMBER,
                              more=FLAG, content=dict(type="string", maxLength=200000))),
         read_file, lambda args, result: f"{result['path']}  {result['start_line']}~{result['end_line']}줄 "
         f"(전체 {result['total_lines']}줄)", "read"),
    Tool("search_files", "내용 검색", "선택한 프로젝트의 파일 내용을 낱말과 의미로 검색한다. 어느 파일인지 모를 때 사용한다.",
         dict(type="object", required=["query"], properties=dict(
             query=dict(type="string", description="찾을 기능, 함수 이름이나 낱말", minLength=1, maxLength=300))),
         dict(type="object", required=["results", "more"], properties=dict(more=FLAG, results=dict(
             type="array", items=dict(type="object", properties=dict(
                 source=NUMBER, path=TEXT, start_line=NUMBER, end_line=NUMBER, content=TEXT))))),
         search_files, lambda args, result: f"{args['query'][:60]}  {len(result['results'])}곳", "read"),
)
