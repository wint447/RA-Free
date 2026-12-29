"""데스크톱 프로젝트 관리용 조회와 출처 검증."""
from hashlib import sha256

from ..database import db_engine
from . import documents
from .index import project_root
from .scanner import decode, scan, safe_path
from .verification import read_verified


def overview(db, project, *, inspect=True):
    """현재 저장된 파일별 조각과 벡터 수를 집계한다."""
    root = project_root(db, project)
    failures, excluded, truncated = [], [], False
    if inspect:
        if not root.is_dir() or not safe_path(root, root):
            raise ValueError("등록한 프로젝트 폴더를 확인하세요.")
        _, truncated = scan(root, failures, excluded=excluded)
    with db_engine(db).connect() as conn:
        rows = conn.exec_driver_sql("""
            SELECT f.path, count(c.id) chunks, count(e.chunk_id) vectors
            FROM project_files f LEFT JOIN file_chunks c ON c.file_id=f.id
            LEFT JOIN chunk_embeddings e ON e.chunk_id=c.id
            WHERE f.project_id=? GROUP BY f.id ORDER BY f.path""", (project,)).mappings()
        files = [dict(row) for row in rows]
        skipped = [f"{r.path} ({r.reason})" for r in conn.exec_driver_sql(
            "SELECT path,reason FROM document_skips WHERE project_id=? ORDER BY path", (project,))]
    return dict(root=str(root), entries=files, document_skips=skipped, excluded=excluded, failures=failures, truncated=truncated)


def preview(db, project, session, model, question, position):
    """화면에서 경로를 받지 않고 현재 대화의 저장된 출처만 읽는다."""
    root = project_root(db, project)
    with db_engine(db).connect() as conn:
        row = conn.exec_driver_sql("""
            SELECT a.path,a.start_line,a.end_line,a.sha256
            FROM answer_sources a JOIN messages m ON m.id=a.message_id
            JOIN sessions s ON s.id=m.session_id JOIN models mo ON mo.id=s.model_id
            JOIN providers p ON p.id=mo.provider_id
            WHERE s.project_id=? AND s.title=? AND mo.name=? AND p.code='ollama'
              AND m.reply_to=? AND a.position=?""",
            (project, session, model, question, position)).first()
    if row is None:
        raise ValueError("현재 대화에서 해당 출처를 찾을 수 없습니다.")
    if not root.is_dir() or not safe_path(root, root):
        raise ValueError("프로젝트 폴더를 확인하세요.")
    allowed, _ = scan(root)
    if not any(e.path == row.path for e in allowed):
        raise ValueError("파일이 없거나 현재 색인 대상에서 제외되었습니다.")
    _, data = read_verified(root, row.path)
    if data is None or sha256(data).hexdigest() != row.sha256:
        raise ValueError("답변 당시 원문과 달라 해당 줄을 표시할 수 없습니다.")
    suffix = (root / row.path).suffix.lower()
    text = documents.extract(data, suffix) if suffix in documents.FORMATS else decode(data)
    if text is None:
        raise ValueError("문자 인코딩을 확인하세요.")
    lines = text.replace("\r\n", "\n").split("\n")
    body = "\n".join(f"{n:5}  {lines[n-1]}" for n in range(row.start_line, min(row.end_line, len(lines))+1))
    return dict(content=body)
