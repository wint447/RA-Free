"""모델이 요청한 도구의 권한 판정과 실행 결과를 감사 기록으로 저장한다."""
from alembic import op

revision = "013"
down_revision = "012"


# 거절한 요청도 남기며 대화 요청이 지워지면 함께 지운다.
def upgrade():
    op.execute("""CREATE TABLE tool_calls (
        id INTEGER PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES generation_runs(request_id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL,
        name TEXT NOT NULL,
        access TEXT,
        status TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','FAILED','DENIED','CANCELLED')),
        error_code TEXT,
        arguments TEXT NOT NULL,
        duration_ms INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(request_id, sequence))""")


# 감사 기록의 유실을 방지하기 위해 백업 복원만 허용한다.
def downgrade():
    raise RuntimeError("이전 버전의 백업본을 사용하세요.")
