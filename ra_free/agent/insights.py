"""로컬 소스의 정적 참조, Git 상태, 프로젝트별 Agent 실행 결과를 조회한다."""
import ast
import os
from pathlib import PurePosixPath
import re
import shutil
import subprocess
from types import SimpleNamespace

from ..database.repositories import tasks
from ..tools import files
from .policy import FINAL


def imports(path, text):
    """Python import와 JS/TS 상대 경로를 실행하지 않고 추출한다."""
    source = PurePosixPath(path)
    if source.suffix in (".py",".pyi"):
        try:
            tree = ast.parse(text)
        except (SyntaxError,ValueError,RecursionError):
            return
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                yield from (item.name.replace(".","/") for item in node.names)
            if isinstance(node,ast.ImportFrom):
                base = list(source.parent.parts)
                if node.level > len(base)+1:
                    continue
                prefix = base[:len(base)+1-node.level] if node.level else []
                module = prefix + (node.module or "").split(".") if node.module else prefix
                if module:
                    yield "/".join(module)
                for item in node.names:
                    yield "/".join(module+[item.name])
    elif source.suffix in (".js",".jsx",".ts",".tsx"):
        for spec in re.findall(r"""(?:from\s*|import\s*(?:\(\s*)?|require\(\s*)['"](\.[^'"]+)['"]""",text):
            parts = list(source.parent.parts)
            for part in spec.split("/"):
                if part=="..":
                    if not parts:
                        break
                    parts.pop()
                elif part not in ("","."):
                    parts.append(part)
            else:
                yield "/".join(parts)


def graph(scope, names):
    """제외 규칙을 통과한 경로 중 명확히 일치하는 직접 의존성만 반환한다."""
    aliases = {}
    for name in names:
        stem = str(PurePosixPath(name).with_suffix(""))
        for alias in {name,stem,stem.removesuffix("/__init__"),stem.removesuffix("/index")}:
            aliases.setdefault(alias,set()).add(name)
    def dependencies(name):
        """선택한 파일 하나의 참조 경로를 해석한다."""
        _,_,lines = files.load(scope,name,exact=True)
        found = set()
        for spec in imports(name,"\n".join(lines)):
            candidates = aliases.get(spec,set())
            if len(candidates)==1:
                found.update(candidates)
        return found-{name}
    return dependencies


def order(scope, rows):
    """의존 대상부터 준비한다. 순환이면 남은 요청 순서를 유지한다."""
    pending = {row["path"]:row for row in rows}
    resolve = graph(scope,pending)
    edges = {name:resolve(name) for name in pending}
    links = [f"{name} → {dep}" for name in pending for dep in sorted(edges[name])]
    ordered = []
    while pending:
        ready = next((n for n in pending if not edges[n].intersection(pending)),None)
        if ready is None:
            links.append("순환 참조 가능 · 남은 요청 순서 유지")
            ordered.extend(pending.values())
            break
        ordered.append(pending.pop(ready))
    return ordered, "참조 후보 · " + (", ".join(links) or "직접 참조 미확인")


def dependencies(m, name):
    """등록된 프로젝트 전체에서 요청한 소스의 직접 참조를 찾는다."""
    m.check_access()
    scope = SimpleNamespace(path=m.db,project_id=m.project,check=m.token.check)
    actual,_,_ = files.load(scope,name)
    _,found,truncated = files.files(scope)
    links = sorted(graph(scope,[e.path for e in found])(actual))
    return f"{actual} 직접 참조 후보\n" + ("\n".join(links) or "확인된 참조 없음") + (
        "\n검색 한도 도달" if truncated else "")


def git_status(m):
    """고정된 Git 읽기 명령만 승인받고 제외된 파일 이름은 출력하지 않는다."""
    m.check_access()
    scope = SimpleNamespace(path=m.db,project_id=m.project,check=m.token.check)
    root,found,_ = files.files(scope)
    executable = shutil.which("git")
    if not executable or not (root/".git").exists():
        raise ValueError("Git 설치와 프로젝트 최상위의 .git 위치를 확인하세요.")
    args = [executable,"--no-optional-locks","-c","core.fsmonitor=false","status",
            "--porcelain=v1","-z","--no-renames","--ignore-submodules=all","--untracked-files=all"]
    diff = args[:4]+["diff","--numstat","-z","--no-ext-diff","--no-textconv","--no-renames","--ignore-submodules=all"]
    commands = [args,diff,diff+["--cached"]]
    command_text = "\n".join(subprocess.list2cmdline(cmd) for cmd in commands)
    m.approve("COMMAND",f"{root}\n{command_text}\nGit 상태와 변경 줄 수 조회 · 저장소의 필터가 실행될 수 있습니다. 계속할까요?")
    m.check_access()
    current,found,_ = files.files(scope)
    if root!=current or shutil.which("git")!=executable:
        raise ValueError("Git 경로 또는 프로젝트가 변경되었습니다.")
    env = {k:v for k,v in os.environ.items() if k.upper() in
           {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","USERPROFILE","HOME","COMSPEC","PATHEXT"}}
    env.update(GIT_TERMINAL_PROMPT="0",GIT_ALLOW_PROTOCOL="",GIT_NO_LAZY_FETCH="1")
    reports = []
    try:
        for cmd in commands:
            m.token.check()
            result = subprocess.run(cmd,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL,timeout=15,check=True,
                                    creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            reports.append([s for s in result.stdout.decode("utf8","replace").split("\0") if s])
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError("Git 상태를 읽지 못했습니다.") from exc
    allowed = {e.path for e in found}
    rows = reports[0]
    stats = {}
    for label,changes in zip(("작업","스테이징"),reports[1:]):
        for record in changes:
            added,deleted,path = record.split("\t",2)
            if path in allowed:
                stats[path] = stats.get(path,"")+f" · {label} +{added} -{deleted}"
    visible = [s+stats.get(s[3:],"") for s in rows if s[3:] in allowed and s[3:].isprintable()]
    return "\n".join(["Git 상태 · 왼쪽은 스테이징, 오른쪽은 작업 폴더, ??는 미추적",
        *visible[:100], f"표시 {min(100,len(visible))}건 · 삭제/제외/한도 초과 등 미표시 {len(rows)-min(100,len(visible))}건"])


def metrics(m):
    """최근 실행 작업의 성공률과 검증 횟수를 계획·조회 작업과 분리한다."""
    rows = [t for t in tasks.recent(m.engine,m.project) if t.mode=="agent" and t.state in FINAL
            and not t.plan_json.get("restore_task")]
    if not rows:
        return "최근 30건 중 종료한 실행 작업이 없습니다."
    done = sum(t.state=="DONE" for t in rows)
    totals = {k:sum(t.plan_json.get(k,0) for t in rows) for k in ("inferences","tool_calls","checks")}
    counts = " · ".join(f"{s} {sum(t.state==s for t in rows)}" for s in sorted(FINAL))
    verified = [t for t in rows if t.plan_json.get("checks")]
    retries = [t for t in verified if t.plan_json["checks"]>1]
    passed = sum(t.state=="DONE" for t in verified)
    recovered = sum(t.state=="DONE" for t in retries)
    verification = f"검증 후 완료 {passed}/{len(verified)} · 재검증 후 완료 {recovered}/{len(retries)}"
    return (f"최근 30건 중 실행 종료 {len(rows)}건 · 완료율 {done/len(rows):.1%} (생성 포함)\n{counts}\n{verification}\n"
            f"평균 활성 시간 {sum(t.active_ms for t in rows)/len(rows)/1000:.2f}초 · "
            f"추론 {totals['inferences']}회 · 도구 {totals['tool_calls']}회 · 검증 명령 {totals['checks']}회")
