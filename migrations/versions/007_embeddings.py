"""파일 조각별 로컬 임베딩 캐시."""
from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    op.execute("""CREATE TABLE chunk_embeddings (
        chunk_id INTEGER PRIMARY KEY NOT NULL REFERENCES file_chunks(id) ON DELETE CASCADE,
        model TEXT NOT NULL, digest TEXT NOT NULL, dimensions INTEGER NOT NULL,
        input_hash TEXT NOT NULL, vector BLOB NOT NULL,
        CHECK(dimensions > 0 AND typeof(vector)='blob' AND length(vector)=dimensions*4)
    )""")


def downgrade():
    op.drop_table("chunk_embeddings")
