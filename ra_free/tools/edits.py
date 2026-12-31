"""EXE에서 검토한 단일 변경안만 한 번 저장한다. 모델 도구로 등록하지 않는다."""
import json
import os
import secrets
import stat
from time import time
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from sqlalchemy import select, update

from ..database import db_engine
from ..database.models import ProjectFile, ToolCall
from ..database.repositories import embeddings as cache
from ..ollama_endpoint import url
from ..rag import embeddings, index
from ..rag.index import project_root
from ..rag.scanner import byte_limit, decode, safe_path, scan
from ..rag.verification import read_verified
from .conflicts import check_preview
from .files import compare_lines
from .registry import load as settings


def encode_change(raw, path, args):
    """원본을 손실 없이 왕복할 수 있는 인코딩만 쓰고 변경 구간 밖의 줄바꿈은 보존한다."""
    text = decode(raw)
    if text is None or "\r" in text.replace("\r\n", ""):
        raise ValueError("지원하지 않는 텍스트 형식입니다.")
    bom, codec = b"", "utf-8"
    for prefix, name in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"\xef\xbb\xbf", "utf-8")):
        if raw.startswith(prefix):
            bom, codec = prefix, name
            break
    else:
        if text.encode() != raw:
            codec = "cp949"
    if bom + text.encode(codec) != raw:
        raise ValueError("원본 인코딩을 보존할 수 없습니다.")
    records = text.split("\n")
    chunks = [line + "\n" for line in records[:-1]]
    if records[-1]:
        chunks.append(records[-1])
    lines = [line.removesuffix("\n").removesuffix("\r") for line in chunks]
    new, diff = compare_lines(path, lines, args)
    start, end = args["start_line"] - 1, args["end_line"]
    endings = [line[len(body):] for line, body in zip(chunks, lines)]
    default = endings[start] or next((e for e in endings if e), "\n")
    changed = []
    for i, line in enumerate(new):
        suffix = endings[end-1] if i == len(new)-1 else endings[start+i] if start+i < end-1 else default
        changed.append(line + suffix)
    output = "".join(chunks[:start] + changed + chunks[end:])
    if not new and end == len(chunks) and start and not endings[-1]:
        output = output.removesuffix(endings[start-1])
    data = bom + output.encode(codec)
    if data == raw or len(data) > byte_limit(path) or decode(data) != output:
        raise ValueError("결과의 크기나 인코딩을 확인하세요.")
    return data, diff, codec, len(new)


def verify_target(root, path, digest):
    """링크, 읽기 전용 파일과 원본 해시가 달라진 파일을 거절한다."""
    file = root / path
    _, raw = read_verified(root, path)
    if raw is None or sha256(raw).hexdigest() != digest:
        raise ValueError("원본이 변경되었거나 접근할 수 없습니다. 미리보기를 다시 만드세요.")
    info = file.stat()
    if info.st_nlink != 1 or not info.st_mode & stat.S_IWRITE or not os.access(file, os.W_OK):
        raise ValueError("하드 링크 또는 읽기 전용 파일은 저장할 수 없습니다.")
    return raw, stat.S_IMODE(info.st_mode)


def transition(db, key, original, saved):
    """다른 승인 창이나 실행이 먼저 사용한 검토 번호는 무효로 한다."""
    with db_engine(db).begin() as conn:
        result = conn.execute(update(ToolCall).where(ToolCall.id == key, ToolCall.arguments == original,
                              ToolCall.status == "COMPLETED", ToolCall.name == "preview_edit")
                              .values(arguments=json.dumps(saved, ensure_ascii=False)))
        if result.rowcount != 1:
            raise ValueError("다른 검토 요청이 있습니다. 변경안을 다시 확인하세요.")


def write_file(db, root, saved, raw, data, mode, key, original, restoring):
    """백업을 검증하고 원본과 같은 폴더에 임시 파일을 만든 뒤 교체한다."""
    path = saved["path"]
    target = root / path
    backup_dir = Path(db).absolute().parent / "backups" / "edits"
    backup_dir.mkdir(parents=True, exist_ok=True)
    if not safe_path(backup_dir, backup_dir):
        raise ValueError("백업 경로를 확인하세요.")
    with NamedTemporaryFile(dir=backup_dir, prefix=f"edit-{key}-", suffix=".bak", delete=False) as backup:
        backup.write(raw)
        backup.flush()
        os.fsync(backup.fileno())
    if Path(backup.name).read_bytes() != raw:
        raise ValueError("원본 백업을 검증하지 못했습니다.")
    temp = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".ra-edit-", delete=False) as out:
            temp = Path(out.name)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        temp.chmod(mode)
        enabled, disabled = settings(db)
        if not enabled or disabled.intersection({"read_file", "preview_edit"}) or project_root(db, saved["project_id"]) != root:
            raise ValueError("프로젝트 또는 도구 설정이 변경되었습니다.")
        if not safe_path(root, temp) or temp.read_bytes() != data:
            raise ValueError("임시 파일 검증에 실패했습니다.")
        # 실제 교체가 실패하면 DB 변경도 롤백한다. 동일 승인으로 두 번 교체할 수 없다.
        digest = sha256(raw).hexdigest()
        name = Path(backup.name).name
        if restoring:
            saved.update(restored=True, restore_backup=name)
        else:
            saved.update(used=True, backup=name, applied_hash=sha256(data).hexdigest(), root=str(root))
        with db_engine(db).begin() as conn:
            result = conn.execute(update(ToolCall).where(ToolCall.id == key, ToolCall.arguments == original,
                                  ToolCall.status == "COMPLETED", ToolCall.name == "preview_edit")
                                  .values(arguments=json.dumps(saved, ensure_ascii=False)))
            if result.rowcount != 1:
                raise ValueError("이미 처리되었거나 검토 정보가 변경되었습니다.")
            verify_target(root, path, digest)
            os.replace(temp, target)
            temp = None
    finally:
        if temp:
            temp.unlink(missing_ok=True)
    return Path(backup.name).name


def recent_edits(db, project):
    """다시 실행한 뒤에도 현재 프로젝트에서 복원할 변경안 번호를 찾는다."""
    if project is None:
        raise ValueError("프로젝트를 선택하세요.")
    root = project_root(db, project)
    rows = []
    with db_engine(db).connect() as conn:
        query = select(ToolCall.id, ToolCall.arguments).where(
            ToolCall.name == "preview_edit", ToolCall.status == "COMPLETED").order_by(ToolCall.id.desc())
        for key, payload in conn.execute(query):
            saved = json.loads(payload)
            if (saved.get("project_id") == project and saved.get("root") == str(root)
                    and saved.get("applied_hash") and not saved.get("restored")):
                rows.append(f"#{key}  {saved['path']}")
                if len(rows) == 30:
                    break
    return dict(message="\n".join(rows) or "복원할 변경안이 없습니다.")


def restore_data(db, root, saved, key, *, previous=None):
    """DB가 가리키는 백업만 읽고 저장 후 타인이 수정한 파일은 거절한다."""
    path = saved["path"]
    if not saved.get("applied_hash") or saved.get("restored") or saved.get("root") != str(root):
        raise ValueError("이 프로젝트에서 복원할 수 있는 변경안이 아닙니다.")
    entries, _ = scan(root, allow_empty=path)
    if not any(entry.path == path for entry in entries):
        raise ValueError("파일이 없거나 접근이 제한되었습니다.")
    if previous is None:
        raw, mode = verify_target(root, path, saved["applied_hash"])
    else:
        if sha256(previous).hexdigest() != saved["applied_hash"]:
            raise ValueError("연속된 변경 기록이 아닙니다.")
        raw, mode = previous, None
    folder = Path(db).absolute().parent / "backups" / "edits"
    name = saved["backup"]
    backup = folder / name
    if (Path(name).name != name or not name.startswith(f"edit-{key}-") or not name.endswith(".bak")
            or not safe_path(folder, folder) or not safe_path(folder, backup) or not backup.is_file()
            or backup.stat().st_size > byte_limit(path)):
        raise ValueError("백업 경로를 확인할 수 없습니다.")
    data = backup.read_bytes()
    if sha256(data).hexdigest() != saved["sha256"]:
        raise ValueError("백업 내용이 변경되어 복원을 중단했습니다.")
    # 교체 당시의 줄 범위를 역순으로 표시한다. 파일 전체 삭제와 빈 줄도 구별한다.
    def lines(blob):
        text = decode(blob).replace("\r\n", "\n")
        return text.removesuffix("\n").split("\n") if text else []
    start, removed, added = saved["range"]
    pos = start - 1
    diff = "\n".join([f"--- 현재/{path}", f"+++ 복원/{path}",
                      f"@@ -{start if added else pos},{added} +{start},{removed} @@",
                      *("-" + line for line in lines(raw)[pos:pos+added]),
                      *("+" + line for line in lines(data)[pos:pos+removed])])
    return raw, mode, data, diff, "백업 원본 그대로"


def reindex(db, project, saved, data):
    """파일 저장 결과와 검색 갱신 결과를 분리한다. 벡터 사용 프로젝트만 로컬에서 재생성한다."""
    path = saved["path"]
    try:
        index.refresh(db, project, only=path)
        with db_engine(db).connect() as conn:
            current = conn.scalar(select(ProjectFile.sha256).where(
                ProjectFile.project_id == project, ProjectFile.path == path))
        if current != (sha256(data).hexdigest() if data else None):
            return "파일 색인 확인 필요 · 프로젝트를 다시 색인하세요."
    except Exception:
        return "파일 색인 실패 · 프로젝트를 다시 색인하세요."
    if saved.get("vectors") and data:
        try:
            with httpx.Client(base_url=url(), trust_env=False, timeout=30) as client:
                embeddings.build(db, project, client, only=path)
        except Exception:
            return "키워드 색인 완료 · 벡터 갱신 실패, 벡터 색인을 다시 실행하세요."
        return "키워드 및 벡터 색인 완료"
    return "키워드 색인 완료"


def snapshot(db, project, key):
    """프로젝트에 귀속된 승인 변경안의 복원 메타데이터만 조회한다."""
    with db_engine(db).connect() as conn:
        original = conn.scalar(select(ToolCall.arguments).where(ToolCall.id == key,
            ToolCall.status == "COMPLETED", ToolCall.name == "preview_edit"))
    saved = json.loads(original or "{}")
    if saved.get("project_id") != project:
        raise ValueError("프로젝트의 변경안 이력을 확인하세요.")
    return saved


def edit_request(db, project, req):
    """검토 시 발급한 일회용 번호와 명시적 승인이 모두 있어야 실제로 저장한다."""
    key, proposal = req.get("preview_id"), req.get("proposal")
    restoring = req["action"] in ("review_restore", "apply_restore")
    if any(type(n) is not int or not 0 < n < 2**63 for n in (project, key)):
        raise ValueError("프로젝트와 변경안 번호를 확인하세요.")
    enabled, disabled = settings(db)
    if not enabled or disabled.intersection({"read_file", "preview_edit"}):
        raise ValueError("파일 도구가 꺼져 있습니다.")
    with db_engine(db).connect() as conn:
        original = conn.scalar(select(ToolCall.arguments).where(ToolCall.id == key,
            ToolCall.status == "COMPLETED", ToolCall.name == "preview_edit"))
    if not original:
        raise ValueError("변경안 기록이 없습니다.")
    saved = json.loads(original)
    if saved.get("project_id") != project:
        raise ValueError("현재 프로젝트의 변경안이 아닙니다.")
    root = project_root(db, project)
    path = saved["path"]
    if restoring:
        try:
            raw, mode, data, diff, codec = restore_data(db, root, saved, key)
        except (OSError, RuntimeError) as exc:
            raise ValueError("원본 파일 또는 백업을 읽을 수 없습니다.") from exc
    else:
        state = check_preview(db, project, key)
        if not state["unchanged"] or saved.get("used"):
            raise ValueError("이미 사용했거나 원본이 달라진 변경안입니다.")
        if not isinstance(proposal, str) or sha256(proposal.encode()).hexdigest() != saved.get("proposal_hash"):
            raise ValueError("미리보기와 요청 내용이 다릅니다.")
        raw, mode = verify_target(root, path, saved["sha256"])
        args = json.loads(proposal)
        try:
            data, diff, codec, added = encode_change(raw, path, args)
        except UnicodeError as exc:
            raise ValueError("원본 인코딩으로 저장할 수 없는 문자가 있습니다.") from exc
        start, end = args["start_line"], args["end_line"]
        saved["range"] = [start, end-start+1, added]
    # 검토한 절대 경로, 원본, 저장할 바이트와 승인 번호를 하나로 묶는다.
    def binding(token):
        return sha256(json.dumps([restoring, project, key, str(root / path), saved["sha256"],
                                  sha256(data).hexdigest(), token]).encode()).hexdigest()
    if req["action"] in ("review_edit", "review_restore"):
        token = secrets.token_hex(32)
        saved["review"] = binding(token)
        saved["expires"] = int(time()) + 600
        transition(db, key, original, saved)
        return dict(approval=token, diff=diff, target=str(root / path), encoding=codec)
    token = req.get("approval")
    if (req["action"] not in ("apply_edit", "apply_restore") or req.get("approved") is not True or not isinstance(token, str)
            or time() >= saved.get("expires", 0) or not secrets.compare_digest(saved.get("review", ""), binding(token))):
        raise ValueError("승인이 없거나 만료되었습니다. 다시 검토하세요.")
    saved.pop("review")
    saved.pop("expires")
    with db_engine(db).connect() as conn:
        saved["vectors"] = saved.get("vectors", False) or bool(cache.versions(conn, project, embeddings.MODEL, 1024))
    try:
        backup = write_file(db, root, saved, raw, data, mode, key, original, restoring)
    except OSError as exc:
        raise ValueError("파일 잠금과 쓰기 권한을 확인하세요.") from exc
    status = reindex(db, project, saved, data)
    operation = "복원" if restoring else "저장"
    return dict(message=f"{path} {operation} 완료 · 백업 {backup} · {status}", backup=backup,
                digest=sha256(data).hexdigest())
