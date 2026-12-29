from alembic import context
from ra_free.database import DB, db_engine

engine = db_engine(context.config.attributes.get("path", DB))
with engine.begin() as conn:
    conn.exec_driver_sql("BEGIN IMMEDIATE")
    context.configure(connection=conn, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()
