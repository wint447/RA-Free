"""실패한 문서를 매 질문마다 변환하지 않도록 파일 지문과 사유만 저장한다."""
from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.execute("""CREATE TABLE document_skips (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        path TEXT NOT NULL, sha256 TEXT NOT NULL, reason TEXT NOT NULL,
        PRIMARY KEY(project_id, path)
    )""")


def downgrade():
    op.drop_table("document_skips")
