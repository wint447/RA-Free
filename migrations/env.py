from datetime import datetime, timezone
from alembic import context
from ra_free.database import DB, backup, db_engine


# 구조를 바꾸기 직전의 DB를 보관한다. 쓰기 잠금을 잡은 뒤 부르므로 동시에 시작해도 한 번만 만든다.
def keep(conn, path):
    tables = {row[0] for row in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
    if not tables - {"alembic_version"}:
        return
    row = conn.exec_driver_sql("SELECT version_num FROM alembic_version").first() if "alembic_version" in tables else None
    now, head = row[0] if row else "000", context.script.get_current_head()
    # 이 프로그램이 모르는 새 구조는 변환할 수 없으므로 백업하지 않고 Alembic이 거절하게 둔다.
    if now == head or now not in {"000"} | {item.revision for item in context.script.walk_revisions()}:
        return
    folder, name = path.parent / "backups", f"before-{now}-to-{head}-"
    # 변환이 계속 실패해도 바뀌지 않은 DB를 시작할 때마다 다시 복사하지 않는다.
    if any(file.stat().st_mtime >= path.stat().st_mtime for file in folder.glob(name + "*.db")):
        return
    backup(path, folder / (name + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".db"))


path = context.config.attributes.get("path", DB)
with db_engine(path).begin() as conn:
    conn.exec_driver_sql("BEGIN IMMEDIATE")
    keep(conn, path)
    context.configure(connection=conn, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()
