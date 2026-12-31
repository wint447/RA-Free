from contextlib import closing
from functools import lru_cache
from threading import RLock
from sqlalchemy import create_engine, event, URL
from sqlalchemy.pool import NullPool
from alembic import command
from alembic.config import Config
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import os
from .. import paths
from ..paths import ROOT

DB = paths.DATA / "ra_free.db"


# 초기 스키마 파일의 SQL 구문을 순서대로 실행한다.
def create_tables(execute):
    sql = Path(__file__).with_name("v1.sql").read_text(encoding="utf8")
    for statement in sql.split(";"):
        if statement.strip():
            execute(statement)


# 모듈 단독 실행에서도 기본 DB 설정만 읽는다. 배포판과 테스트용 명시 경로는 항상 SQLite다.
def backend():
    if paths.PACKAGED:
        return "sqlite"
    env = paths.ENV
    if env.is_file():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip().startswith("DB_"):
                os.environ.setdefault(name.strip(), value.strip().strip("\"'"))
    value = os.getenv("DB_BACKEND","sqlite").lower()
    if value not in ("sqlite","postgresql"):
        raise ValueError("DB_BACKEND는 sqlite 또는 postgresql이어야 합니다.")
    return value


# DB 경로별로 SQLAlchemy 엔진을 생성하고 캐시한다.
@lru_cache(maxsize=16)
def db_engine(path=DB):
    if path == DB and backend() == "postgresql":
        from .postgres import connect_engine
        return connect_engine()
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)), poolclass=NullPool)

    # SQLite 연결마다 외래키 검사와 잠금 대기 시간을 설정한다.
    @event.listens_for(engine, "connect")
    def configure(con, record):
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=10000")
    return engine


lock = RLock()


# 최신 마이그레이션을 적용하고 누락된 기본 데이터를 등록한다.
def initialize(path=DB):
    with lock:
        if db_engine(path).dialect.name == "sqlite":
            config = Config(str(ROOT / "alembic.ini"))
            config.attributes["path"] = path
            command.upgrade(config, "head")
        from sqlalchemy.orm import Session
        from .models import ModelSettings
        from .repositories import models, projects, providers, settings
        from .repositories.runs import recover
        with Session(db_engine(path)) as db, db.begin():
            recover(db)
            if not paths.PACKAGED:
                projects.register(db, "RA-Free", str(ROOT))
            for code in ("ollama", "openai", "anthropic", "gemini"):
                providers.register(db, code, code == "ollama")
            model_id = models.resolve(db, "ollama", "qwen3:4b-instruct")
            if db.get(ModelSettings, model_id) is None:
                db.add(ModelSettings(model_id=model_id))
            settings.default(db, "history_turns", "10")

# DB를 새 파일에 복사하고 무결성과 외래키를 검사한다.
def backup(source=DB, target=None):
    if source == DB and backend() == "postgresql":
        from .postgres import dump
        return dump(source.parent / "backups", target)
    if target is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = source.parent / "backups" / f"ra_free-{stamp}.db"
    with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro", uri=True)) as src:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch(exist_ok=False)
        with closing(sqlite3.connect(target)) as dest:
            src.backup(dest)
            if dest.execute("PRAGMA integrity_check").fetchone() != ("ok",) or dest.execute(
                    "PRAGMA foreign_key_check").fetchone():
                raise sqlite3.DatabaseError("복사본 무결성 검사 실패")
    return target

