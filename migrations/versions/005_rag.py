from alembic import op

revision = "005"
down_revision = "004"


# 기존 대화는 유지하고 프로젝트 파일 색인과 요청별 참고 조각 수를 추가한다.
def upgrade():
    op.execute("""CREATE TABLE project_files (
        id INTEGER PRIMARY KEY NOT NULL,
        project_id INTEGER NOT NULL REFERENCES projects(id),
        path TEXT NOT NULL, size INTEGER NOT NULL, mtime INTEGER NOT NULL,
        UNIQUE(project_id, path)
    )""")
    op.execute("""CREATE TABLE file_chunks (
        id INTEGER PRIMARY KEY NOT NULL,
        file_id INTEGER NOT NULL REFERENCES project_files(id) ON DELETE CASCADE,
        start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, content TEXT NOT NULL
    )""")
    op.execute("CREATE INDEX chunk_file ON file_chunks(file_id)")
    op.execute("""CREATE VIRTUAL TABLE chunk_search USING fts5(
        path, body, tokenize="unicode61 remove_diacritics 0 tokenchars '_'")""")
    op.execute("ALTER TABLE context_logs ADD COLUMN source_count INTEGER NOT NULL DEFAULT 0")


# 색인만 되돌리다 대화 통계를 잃지 않도록 이전 백업을 사용한다.
def downgrade():
    raise RuntimeError("004 백업본을 사용하세요.")
