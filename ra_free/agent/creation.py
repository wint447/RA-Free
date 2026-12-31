"""19-7. 사용자가 지정한 새 경로만 승인 후 배타적으로 생성한다."""
from fnmatch import fnmatch
from hashlib import sha256
import os
from pathlib import PureWindowsPath
import re

from ..database.repositories import embeddings as cache
from ..rag import embeddings, scanner
from ..rag.index import project_root
from ..rag.verification import read_verified
from ..tools import edits


def parse(goal):
    """경로에 공백이 있으면 큰따옴표를 사용한다."""
    match = re.fullmatch(r'(create|mkdir)\s+(?:"([^"]+)"|([^\s"]+))(?:\s+(.+))?', goal.strip(), re.S)
    if not match:
        raise ValueError('사용법: /agent create "경로" [내용 지시] 또는 /agent mkdir 경로')
    kind, quoted, plain, instruction = match.groups()
    if kind == "mkdir" and instruction:
        raise ValueError("폴더 경로 하나만 지정하세요.")
    return kind, (quoted or plain).replace("\\", "/"), instruction


def inspect(root, name, folder):
    """프로젝트 제외 규칙, 예약 이름, 링크, 기존 경로를 검사하고 누락 경로를 반환한다."""
    parts = name.split("/")
    if not scanner.safe_path(root, root) or len(parts) > 16 or len(name) > 240:
        raise ValueError("프로젝트 경로나 생성 경로 길이를 확인하세요.")
    rules = scanner.load_rules(root)
    missing = []
    path = root
    for i, part in enumerate(parts):
        directory = folder or i < len(parts)-1
        if (not part or part.startswith(".") or part != part.strip() or part.endswith(".")
                or re.search(r'[<>:"|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]', part)
                or PureWindowsPath(part).is_reserved()
                or directory and part.lower() in scanner.SKIP_DIRS
                or any(fnmatch(part.lower(), p) for p in scanner.SECRETS + scanner.SKIP_FILES)
                or scanner.ignored(rules, "/".join(parts[:i+1]), part, directory)):
            raise ValueError("허용되지 않거나 제외된 경로입니다.")
        path /= part
        if not directory and (path.suffix.lower()[1:] not in scanner.EXTENSIONS
                              or path.suffix.lower() in scanner.FORMATS):
            raise ValueError("지원하는 텍스트 파일 확장자를 지정하세요.")
        if os.path.lexists(path):
            if i == len(parts)-1 or not scanner.safe_path(root, path) or not path.is_dir():
                raise ValueError("이미 존재하는 대상이거나 안전하지 않은 상위 경로입니다.")
        else:
            missing.append(path)
    return missing


def content(answer):
    """모델이 붙인 바깥 코드 펜스만 제거하고 승인할 UTF-8 바이트를 확정한다."""
    if answer.lstrip().startswith("```"):
        match = re.fullmatch(r"\s*```[^\n]*\n(.*?)^```\s*", answer, re.S | re.M)
        if not match:
            raise ValueError("생성된 코드 블록이 완전하지 않습니다.")
        answer = match[1]
    answer = answer.replace("\r\n", "\n")
    data = answer.encode("utf8")
    if (not answer.strip() or len(data) > 65536 or len(answer.splitlines()) > 1000
            or re.search(r"[\x00-\x08\x0b-\x1f\u202a-\u202e\u2066-\u2069]", answer)
            or scanner.CREDENTIAL.search(answer)):
        raise ValueError("생성 내용이 비었거나 크기, 제어 문자, 인증 정보 제한에 걸렸습니다.")
    return data


def run(manager):
    """경로 승인과 전체 내용 승인을 분리하고 생성 후 실제 결과를 대조한다."""
    task = manager.task
    kind, name, instruction = parse(task.goal)
    folder = kind == "mkdir"
    manager.check_access()
    root = project_root(manager.db, manager.project)
    missing = inspect(root, name, folder)
    label = "폴더" if folder else ("UTF-8 파일" if instruction else "빈 파일")
    plan = f"{label} 생성 · {root}\n" + "\n".join(str(p.relative_to(root)) for p in missing)
    manager.move("WAIT_PLAN", meta={"creation":kind, "target":[name,None,None], "root":str(root)})
    manager.approve("PLAN", plan + "\n생성 미리보기를 준비할까요?")
    manager.move("PROPOSING")
    data = b""
    if instruction:
        # 독립적인 글쓰기에는 관련 없는 프로젝트 검색 결과를 첨부하지 않는다.
        standalone = name.lower().endswith(".txt") and not re.search(
            r"참고|자료|기반|파일|프로젝트|코드|문서|로그|요약|검색|읽어|이전|대화|출처|바탕|정리|[.]\w+", instruction)
        answer, _, _ = manager.ask("새 파일의 전체 내용만 출력하세요. 설명, 코드 펜스, 도구 호출 없이 작성하세요.\n" + instruction, set(), standalone=standalone)
        data = content(answer)
    digest = sha256(data).hexdigest()
    manager.move("WAIT_EDIT", meta={"expected":digest})
    diff = plan + "".join("\n+" + line for line in data.decode().split("\n") if data)
    manager.approve("EDIT", "신규 생성", preview_id=0, target=str(root/name),
                    encoding=f"{label} · {len(data)} bytes", diff=diff)
    manager.check_access()
    if root != project_root(manager.db,manager.project) or inspect(root,name,folder) != missing:
        raise ValueError("승인 대기 중 경로가 변경되었습니다.")
    manager.consume("edits")
    manager.move("APPLYING")
    created = []
    try:
        for path in missing:
            manager.token.check()
            if not scanner.safe_path(root,path.parent):
                raise ValueError("상위 경로가 변경되었습니다.")
            if folder or path != missing[-1]:
                path.mkdir()
                created.append(path)
            else:
                with path.open("xb") as out:
                    created.append(path)
                    out.write(data)
        identities = [identity(root,p) for p in created]
        manager.move("VERIFYING", meta={"created":name,"created_paths":identities})
        if folder:
            verified = path.is_dir() and scanner.safe_path(root,path)
        else:
            verified = read_verified(root,name) == ("read",data)
        if not verified:
            raise ValueError("생성 결과를 확인할 수 없습니다.")
        result = f"{label} 생성 확인 · {name}"
        if data:
            with manager.engine.connect() as conn:
                vectors = bool(cache.versions(conn, manager.project, embeddings.MODEL, 1024))
            result += " · " + edits.reindex(manager.db, manager.project, {"path":name, "vectors":vectors}, data)
        manager.move("DONE", after_hash=None if folder else digest,
                     meta={"result":result, "creation_verified":True})
    except Exception:
        if created:
            manager.move("PARTIAL", meta={"result":"생성 경로 확인 필요 · " + str(created[-1])})
        raise


def identity(root, path):
    """이름이 같은 다른 파일이나 폴더와 구분할 파일 시스템 식별자를 기록한다."""
    info = path.lstat()
    return [path.relative_to(root).as_posix(),info.st_dev,info.st_ino,getattr(info,"st_birthtime_ns",0)]


def check_created(root, meta):
    """기록에 있는 연속된 경로만 허용하고, 다른 항목이나 수정이 생기면 중단한다."""
    records = meta.get("created_paths",[])
    if not records or str(root)!=meta["root"] or records[-1][0]!=meta["created"]:
        raise ValueError("생성 당시 경로 기록이 없어 자동 복원할 수 없습니다.")
    paths = []
    for record in records:
        path = root/record[0]
        if (not scanner.safe_path(root,path) or identity(root,path)!=record
                or not record[2] or paths and path.parent!=paths[-1]):
            raise ValueError("생성 이후 경로가 교체되었습니다.")
        paths.append(path)
    raw = None
    for i,path in enumerate(paths):
        if i==len(paths)-1 and meta["creation"]=="create":
            raw,_ = edits.verify_target(root,meta["created"],meta["expected"])
        elif not path.is_dir() or set(path.iterdir())!=set(paths[i+1:i+2]):
            raise ValueError("생성한 폴더에 다른 항목이 있어 복원을 중단했습니다.")
    return paths,raw


def undo(m, prior):
    """생성 원본을 백업하고 승인된 파일과 빈 폴더만 안쪽부터 제거한다."""
    from pathlib import Path
    from tempfile import NamedTemporaryFile
    from .batch import checkpoint
    root = project_root(m.db,m.project)
    meta = prior.plan_json
    paths,raw = check_created(root,meta)
    label = "\n".join("-"+p.relative_to(root).as_posix() for p in reversed(paths))
    m.move("WAIT_PLAN",meta={"restore_task":prior.id,"root":str(root)})
    m.approve("PLAN",f"작업 #{prior.id}에서 생성한 경로 제거를 검토할까요?\n{label}")
    m.move("PROPOSING")
    diff = label
    if raw is not None:
        diff += "\n" + "\n".join("-"+line for line in raw.decode().split("\n"))
    m.move("WAIT_EDIT")
    m.approve("EDIT","생성 취소",preview_id=-1,target=str(root),encoding="생성 경로 제거",diff=diff)
    m.check_access()
    if project_root(m.db,m.project)!=root:
        raise ValueError("프로젝트 루트가 변경되었습니다.")
    m.consume("edits")
    m.move("APPLYING")
    if raw is not None:
        folder = Path(m.db).absolute().parent/"backups"/"edits"
        folder.mkdir(parents=True,exist_ok=True)
        if not scanner.safe_path(folder,folder):
            raise ValueError("백업 위치를 확인하세요.")
        with NamedTemporaryFile(dir=folder,prefix=f"created-{prior.id}-",suffix=".bak",delete=False) as out:
            out.write(raw)
        if Path(out.name).read_bytes()!=raw:
            raise ValueError("백업 검증 실패")
        checkpoint(m,creation_backup=Path(out.name).name)
        m.note(f"생성 파일 백업 · {out.name}")
    check_created(root,meta)
    removed = []
    for path in reversed(paths):
        m.token.check()
        if not scanner.safe_path(root,path) or identity(root,path)!=meta["created_paths"][-1-len(removed)]:
            raise ValueError("경로가 변경되었습니다.")
        if raw is not None and path==paths[-1]:
            edits.verify_target(root,meta["created"],meta["expected"])
            path.unlink()
        else:
            path.rmdir()
        removed.append(path.relative_to(root).as_posix())
        checkpoint(m,restored=removed,result="제거 완료 · "+", ".join(removed))
    stamp = sha256(label.encode()).hexdigest()
    m.move("VERIFYING",meta={"restore_hash":stamp})
    if any(os.path.lexists(p) for p in paths):
        raise ValueError("경로 제거 결과를 확인하세요.")
    if raw is not None:
        m.note(edits.reindex(m.db,m.project,{"path":meta["created"]},b""))
    m.move("DONE",after_hash=stamp,meta={"result":f"작업 #{prior.id} 생성 취소 확인"})
