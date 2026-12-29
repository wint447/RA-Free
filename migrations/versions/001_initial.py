from alembic import op
from ra_free.database import create_tables

revision = "001"
down_revision = None


# 최초 버전의 테이블과 인덱스를 생성한다.
def upgrade():
    create_tables(op.get_bind().exec_driver_sql)


# 데이터 손실을 막기 위해 초기 스키마 삭제를 차단한다.
def downgrade():
    raise RuntimeError("데이터 보호를 위해 이전 백업본으로 복원하세요.")
