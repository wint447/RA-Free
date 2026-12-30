"""SQLite와 PostgreSQL의 매개변수, 쓰기 잠금, UPSERT 차이를 처리한다."""
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert


def postgres(db):
    engine = db.get_bind() if hasattr(db, "get_bind") else db
    return engine.dialect.name == "postgresql"


def insert(db, table):
    return (pg_insert if postgres(db) else sqlite_insert)(table)


def write_lock(conn):
    """짧은 예산 및 색인 갱신 트랜잭션을 프로세스 간 직렬화한다."""
    if postgres(conn):
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(782019)")
    else:
        conn.exec_driver_sql("BEGIN IMMEDIATE")


def execute(conn, sql, args=()):
    """고정 SQL의 위치 매개변수 표기만 변환한다. 값은 드라이버에 바인딩한다."""
    if postgres(conn):
        sql = sql.replace("%","%%").replace("?", "%s")
    return conn.exec_driver_sql(sql, args)
