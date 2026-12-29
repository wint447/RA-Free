from alembic import op

revision = "003"
down_revision = "002"


# 기존 대화와 분리된 지침, 모델 설정, 요약, 요청 통계 테이블을 추가한다.
def upgrade():
    op.execute("""CREATE TABLE system_prompts (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, content TEXT NOT NULL,
        session_id INTEGER UNIQUE REFERENCES sessions(id),
        CHECK ((scope IN ('system','user') AND session_id IS NULL)
            OR (scope='session' AND session_id IS NOT NULL)))""")
    op.execute("CREATE UNIQUE INDEX prompt_global ON system_prompts(scope) WHERE session_id IS NULL")
    op.execute("""CREATE TABLE model_settings (
        model_id INTEGER PRIMARY KEY REFERENCES models(id),
        context_tokens INTEGER NOT NULL DEFAULT 4096,
        output_tokens INTEGER NOT NULL DEFAULT 1024,
        CHECK (output_tokens > 0 AND context_tokens >= output_tokens + 256))""")
    op.execute("INSERT INTO model_settings(model_id) SELECT id FROM models")
    op.execute("""CREATE TABLE conversation_summaries (
        session_id INTEGER PRIMARY KEY REFERENCES sessions(id),
        through_id INTEGER NOT NULL, content TEXT NOT NULL,
        FOREIGN KEY(session_id,through_id) REFERENCES messages(session_id,id))""")
    op.execute("""CREATE TABLE context_logs (
        message_id INTEGER PRIMARY KEY REFERENCES messages(id),
        estimated_input INTEGER NOT NULL, output_budget INTEGER NOT NULL,
        context_limit INTEGER NOT NULL, history_pairs INTEGER NOT NULL,
        memory_count INTEGER NOT NULL, compressed INTEGER NOT NULL)""")


# 사용자 설정과 요약 유실을 막기 위해 이전 백업으로 복원한다.
def downgrade():
    raise RuntimeError("이전 백업을 사용하세요.")
