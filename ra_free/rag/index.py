"""변경된 파일만 다시 읽어 검색 색인을 최신 상태로 유지한다."""
from hashlib import sha256
import os
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database.dialect import execute, write_lock
from ..database import db_engine, repository
from ..database.models import FileChunk, Project, ProjectFile
from ..diagnostics import trace
from . import documents
from .scanner import blocked, byte_limit, decode, safe_path, scan, split
from .terms import index_terms


# 색인할 폴더를 확인하고 이미 등록된 경로면 기존 프로젝트를 반환한다.
def register(path, folder, name=None):
    root = Path(folder.strip())
    if not folder.strip() or not root.is_absolute() or not root.is_dir():
        raise ValueError("존재하는 프로젝트 폴더의 전체 경로를 입력하세요.")
    root = root.resolve()
    if root == Path(root.anchor) or root == Path(os.path.expanduser("~")).resolve():
        raise ValueError("드라이브나 사용자 폴더 전체 대신 프로젝트 폴더를 선택하세요.")
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db, db.begin():
        row = db.scalar(select(Project).where(func.lower(Project.root_path) == str(root).lower()))
        if row is None:
            row = Project(name=(name or "").strip() or root.name, root_path=str(root))
            db.add(row)
            db.flush()
        return row.id


# 등록된 프로젝트와 색인된 파일 및 조각 수를 반환한다.
def projects(path):
    repository.ensure_ready(path)
    stmt = (select(Project.id, Project.name, func.count(ProjectFile.id.distinct()).label("files"),
                   func.count(FileChunk.id).label("chunks"))
            .outerjoin(ProjectFile, ProjectFile.project_id == Project.id)
            .outerjoin(FileChunk, FileChunk.file_id == ProjectFile.id)
            .group_by(Project.id).order_by(Project.id))
    with db_engine(path).connect() as db:
        return [dict(row) for row in db.execute(stmt).mappings()]


# 등록된 프로젝트의 루트 경로를 조회한다.
def project_root(path, project_id):
    repository.ensure_ready(path)
    with db_engine(path).connect() as db:
        root = db.scalar(select(Project.root_path).where(Project.id == project_id))
    if root is None:
        raise LookupError("등록되지 않은 프로젝트입니다.")
    return Path(root)


# 파일 하나의 조각과 검색어를 함께 삭제한다.
def remove(db, project_id, file):
    args = (project_id, file)
    execute(db, """DELETE FROM chunk_search WHERE rowid IN (SELECT c.id FROM file_chunks c
        JOIN project_files f ON f.id=c.file_id WHERE f.project_id=? AND f.path=?)""", args)
    execute(db, "DELETE FROM project_files WHERE project_id=? AND path=?", args)


# 추가·변경·삭제된 파일만 한 트랜잭션으로 반영하고 처리 결과를 반환한다.
def refresh(path, project_id, *, progress=None, check=None, excluded=None, retry_documents=False, only=None):
    root = project_root(path, project_id)
    if not root.is_dir():
        raise ValueError("프로젝트 폴더를 찾을 수 없습니다. 이동하거나 삭제했는지 확인하세요.")
    if not safe_path(root, root):
        raise ValueError("등록된 프로젝트 경로가 변경되었습니다.")
    failures = []
    found, truncated = scan(root, failures, excluded=excluded, check=check)
    with db_engine(path).connect() as db:
        known = dict(db.execute(select(ProjectFile.path, ProjectFile.sha256)
                                .where(ProjectFile.project_id == project_id)).all())
        previous = {r.path: (r.sha256, r.reason) for r in execute(db,
            "SELECT path,sha256,reason FROM document_skips WHERE project_id=?", (project_id,))}
    # 단일 파일 갱신에서는 다른 파일의 삭제 및 문서 건너뛰기 상태를 건드리지 않는다.
    if only is not None:
        found = [entry for entry in found if entry.path == only]
        known = {only: known[only]} if only in known else {}
        previous = {only: previous[only]} if only in previous else {}
    skipped = previous.copy() if truncated or failures else {}
    # 탐색이 불완전하면 보이지 않은 파일의 삭제 판정을 다음으로 미룬다.
    gone = set() if truncated or failures else known.keys() - {e.path for e in found}
    parsed = []
    for number, entry in enumerate(found):
        if check:
            check()
        if progress and number % max(1, len(found) // 100) == 0:
            progress(number, len(found))
        file = root / entry.path
        try:
            if not safe_path(root, file):
                raise OSError
            with file.open("rb") as stream:
                data = stream.read(byte_limit(file) + 1)
            if len(data) != entry.size:
                raise OSError
        except (OSError, RuntimeError):
            failures.append(entry.path + " (읽기 실패, 다음 색인에서 재시도)")
            continue
        digest = sha256(data).hexdigest()
        if known.get(entry.path) == digest:
            continue
        suffix = file.suffix.lower()
        if suffix in documents.FORMATS:
            cached = previous.get(entry.path)
            if not retry_documents and cached and cached[0] == digest:
                skipped[entry.path] = cached
                continue
            try:
                text = documents.extract(data, suffix)
            except documents.DocumentError as exc:
                skipped[entry.path] = (digest, str(exc))
                if entry.path in known:
                    gone.add(entry.path)
                continue
            skipped.pop(entry.path, None)
        else:
            text = decode(data)
        if text is None or blocked(entry.path, text):
            failures.append(entry.path + (" (인코딩 또는 바이너리)" if text is None else " (인증 설정 제외)"))
            if entry.path in known:
                gone.add(entry.path)
            continue
        chunks = [(start, end, body, index_terms(body)) for start, end, body in split(text)]
        parsed.append((entry, digest, chunks))
    if check:
        check()
    if parsed or gone or previous != skipped:
        with trace("rag.index"):
            with db_engine(path).begin() as db:
                write_lock(db)
                for name in previous.keys() - skipped.keys():
                    execute(db, "DELETE FROM document_skips WHERE project_id=? AND path=?",
                                       (project_id, name))
                for name, value in skipped.items():
                    if previous.get(name) != value:
                        execute(db, "INSERT INTO document_skips(project_id,path,sha256,reason)"
                                           " VALUES(?,?,?,?) ON CONFLICT(project_id,path) DO UPDATE SET sha256=excluded.sha256,reason=excluded.reason", (project_id, name, *value))
                for file in gone:
                    remove(db, project_id, file)
                for entry, digest, chunks in parsed:
                    remove(db, project_id, entry.path)
                    file_id = execute(db,
                        "INSERT INTO project_files(project_id,path,size,mtime,sha256) VALUES(?,?,?,?,?) RETURNING id",
                        (project_id, entry.path, entry.size, entry.mtime, digest)).scalar_one()
                    names = index_terms(entry.path)
                    for start, end, body, terms in chunks:
                        key = execute(db,
                            "INSERT INTO file_chunks(file_id,start_line,end_line,content) VALUES(?,?,?,?) RETURNING id",
                            (file_id, start, end, body)).scalar_one()
                        execute(db, "INSERT INTO chunk_search(rowid,path,body) VALUES(?,?,?)",
                                           (key, names, terms))
    if progress:
        progress(len(found), len(found))
    return dict(files=len((known.keys() - gone) | {entry.path for entry, _, _ in parsed}),
                updated=len(parsed), removed=len(gone), truncated=truncated, failures=failures,
                document_skips=[f"{name} ({value[1]})" for name, value in sorted(skipped.items())])


# 열려 있는 트랜잭션에서 프로젝트의 검색어, 조각과 파일 목록을 지운다.
def wipe(db, project_id):
    execute(db, """DELETE FROM chunk_search WHERE rowid IN (SELECT c.id FROM file_chunks c
        JOIN project_files f ON f.id=c.file_id WHERE f.project_id=?)""", (project_id,))
    execute(db, "DELETE FROM document_skips WHERE project_id=?", (project_id,))
    execute(db, "DELETE FROM project_files WHERE project_id=?", (project_id,))


# 대화와 프로젝트 등록은 유지하고 저장된 파일 내용만 지운다.
def clear(path, project_id):
    project_root(path, project_id)
    with db_engine(path).begin() as db:
        write_lock(db)
        wipe(db, project_id)
