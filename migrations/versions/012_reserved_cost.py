"""외부 요청마다 전송 전에 예약한 최대 비용을 저장한다."""
from alembic import op

revision = "012"
down_revision = "011"


# 이전 요청은 예약 금액을 알 수 없으므로 비워 둔다.
def upgrade():
    op.execute("ALTER TABLE generation_runs ADD COLUMN reserved_cost REAL CHECK(reserved_cost >= 0)")


# 비용 기록의 유실을 방지하기 위해 백업 복원만 허용한다.
def downgrade():
    raise RuntimeError("이전 버전의 백업본을 사용하세요.")
