"""모델별 최대 컨텍스트, 토큰 보정값과 측정한 가중치 버전을 저장한다."""
from alembic import op

revision = "011"
down_revision = "010"


# 기존 한도를 유지하고 측정 전 모델은 지금까지의 추정 방식을 그대로 사용한다.
def upgrade():
    op.execute("ALTER TABLE model_settings ADD COLUMN max_context INTEGER CHECK(max_context > 0)")
    op.execute("ALTER TABLE model_settings ADD COLUMN token_scale REAL NOT NULL DEFAULT 1.0 "
               "CHECK(token_scale > 0)")
    op.execute("ALTER TABLE model_settings ADD COLUMN digest TEXT")


# 사용자가 정한 한도의 유실을 방지하기 위해 백업 복원만 허용한다.
def downgrade():
    raise RuntimeError("이전 버전의 백업본을 사용하세요.")
