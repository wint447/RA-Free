"""검색 색인을 지워도 답변에 전달한 출처는 보존한다."""
from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.execute("""CREATE TABLE answer_sources (
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position > 0),
        path TEXT NOT NULL, start_line INTEGER NOT NULL CHECK(start_line > 0),
        end_line INTEGER NOT NULL CHECK(end_line >= start_line),
        method TEXT NOT NULL CHECK(method IN ('keyword','vector','hybrid')),
        sha256 TEXT, PRIMARY KEY(message_id, position)
    )""")


def downgrade():
    op.drop_table("answer_sources")
