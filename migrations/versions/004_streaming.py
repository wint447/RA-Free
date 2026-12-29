from alembic import op

revision = "004"
down_revision = "003"


# 생성 중인 요청과 통계를 기존 대화 이력과 분리한다.
def upgrade():
    op.execute("""CREATE TABLE generation_runs (
        request_id TEXT PRIMARY KEY NOT NULL, owner_pid INTEGER NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, session TEXT NOT NULL,
        project_id INTEGER REFERENCES projects(id), mode TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN
            ('PENDING','GENERATING','COMPLETED','CANCELLED','FAILED','INTERRUPTED')),
        message_id INTEGER UNIQUE REFERENCES messages(id),
        partial TEXT, error_code TEXT, finish_reason TEXT,
        first_token_ms INTEGER, total_duration_ms INTEGER,
        load_ms INTEGER, prompt_eval_ms INTEGER, generation_ms INTEGER,
        input_tokens INTEGER, output_tokens INTEGER,
        prompt_tokens_per_second REAL, tokens_per_second REAL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    op.execute("CREATE INDEX run_status ON generation_runs(status,created_at)")


# 부분 답변 유실을 방지하기 위해 이전 백업을 사용한다.
def downgrade():
    raise RuntimeError("003 백업본을 사용하세요.")
