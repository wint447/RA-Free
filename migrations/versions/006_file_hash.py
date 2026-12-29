from alembic import op

revision = "006"
down_revision = "005"


# 기존 파일은 다음 색인에서 원본 바이트의 SHA-256을 채운다.
def upgrade():
    op.execute("ALTER TABLE project_files ADD COLUMN sha256 TEXT")


def downgrade():
    op.execute("ALTER TABLE project_files DROP COLUMN sha256")
