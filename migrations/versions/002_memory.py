from alembic import op

revision = "002"
down_revision = "001"


# 기존 기억의 ID와 세션을 유지하면서 개인 및 프로젝트 범위를 추가한다.
def upgrade():
    op.execute("""CREATE TABLE scoped_memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scope TEXT NOT NULL DEFAULT 'session',
        session_id INTEGER REFERENCES sessions(id),
        project_id INTEGER REFERENCES projects(id),
        content TEXT NOT NULL,
        importance INTEGER NOT NULL DEFAULT 5 CHECK(importance BETWEEN 1 AND 10),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK ((scope='user' AND session_id IS NULL AND project_id IS NULL)
            OR (scope='project' AND session_id IS NULL AND project_id IS NOT NULL)
            OR (scope='session' AND session_id IS NOT NULL AND project_id IS NULL))
    )""")
    op.execute("""INSERT INTO scoped_memories(id,session_id,content,importance,created_at)
                  SELECT id,session_id,content,importance,created_at FROM memories""")
    op.execute("DROP TABLE memories")
    op.execute("ALTER TABLE scoped_memories RENAME TO memories")
    op.execute("CREATE INDEX memory_scope ON memories(session_id,importance)")
    op.execute("CREATE INDEX memory_project ON memories(scope,project_id,importance)")


# 범위가 넓은 기억의 유실을 방지하기 위해 백업 복원만 허용한다.
def downgrade():
    raise RuntimeError("이전 버전의 백업본을 사용하세요.")
