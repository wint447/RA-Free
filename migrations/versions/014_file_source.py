"""모델이 직접 읽은 파일도 답변의 출처로 저장할 수 있게 한다."""
from alembic import op

revision = "014"
down_revision = "013"


# SQLite는 검사 조건만 바꿀 수 없으므로 같은 내용의 새 표로 옮긴다.
def upgrade():
    op.execute("""CREATE TABLE answer_sources_new (
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position > 0),
        path TEXT NOT NULL,
        start_line INTEGER NOT NULL CHECK(start_line > 0),
        end_line INTEGER NOT NULL CHECK(end_line >= start_line),
        method TEXT NOT NULL CHECK(method IN ('keyword','vector','hybrid','file')),
        sha256 TEXT,
        PRIMARY KEY(message_id, position))""")
    op.execute("""INSERT INTO answer_sources_new(message_id,position,path,start_line,end_line,method,sha256)
        SELECT message_id,position,path,start_line,end_line,method,sha256 FROM answer_sources""")
    op.execute("DROP TABLE answer_sources")
    op.execute("ALTER TABLE answer_sources_new RENAME TO answer_sources")


# 저장된 출처의 유실을 방지하기 위해 백업 복원만 허용한다.
def downgrade():
    raise RuntimeError("이전 버전의 백업본을 사용하세요.")
