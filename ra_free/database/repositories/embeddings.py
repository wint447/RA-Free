"""프로젝트 단위 임베딩 조회 및 조건부 저장."""
from hashlib import sha256
from struct import unpack

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from .. import db_engine
from ..models import ChunkEmbedding as E, FileChunk as C, ProjectFile as F


def inputs(path, project, spec, *, cached=False):
    """경로와 본문이 모두 일치하는 캐시만 사용한다."""
    columns = [C.id, F.path, C.content, E.model, E.digest, E.dimensions, E.input_hash]
    if cached:
        columns.append(E.vector)
    stmt = (select(*columns).select_from(C).join(F, F.id == C.file_id)
            .outerjoin(E, E.chunk_id == C.id).where(F.project_id == project).order_by(C.id))
    with db_engine(path).connect() as db:
        rows = db.execute(stmt).all()
    for row in rows:
        text = row.path + "\n" + row.content
        fingerprint = sha256(text.encode()).hexdigest()
        valid = (row.model, row.digest, row.dimensions, row.input_hash) == (*spec, fingerprint)
        if cached and valid:
            yield row.id, unpack(f"<{row.dimensions}f", row.vector)
        elif not cached and not valid:
            yield row.id, text, fingerprint


def save_batch(path, project, spec, batch, blobs):
    """추론 중 재색인으로 조각 ID가 재사용되면 오래된 결과를 저장하지 않는다."""
    with db_engine(path).begin() as db:
        db.exec_driver_sql("BEGIN IMMEDIATE")
        stmt = (select(C.id, F.path, C.content).join(F, C.file_id == F.id)
                .where(F.project_id == project, C.id.in_([item[0] for item in batch])))
        current = {row.id: row.path + "\n" + row.content for row in db.execute(stmt)}
        for (key, text, fingerprint), blob in zip(batch, blobs, strict=True):
            if current.get(key) != text:
                raise RuntimeError("색인이 변경되었습니다. 다시 실행하세요.")
            values = dict(model=spec[0], digest=spec[1], dimensions=spec[2],
                          input_hash=fingerprint, vector=blob)
            db.execute(insert(E).values(chunk_id=key, **values).on_conflict_do_update(
                index_elements=[E.chunk_id], set_=values))
