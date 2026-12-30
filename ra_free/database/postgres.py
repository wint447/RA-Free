"""PostgreSQL 연결 설정과 읽기 전용 스키마 진단. SQLite 자동 초기화와 분리한다."""
import os
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool


def connect_engine(config=None):
    """비밀번호를 문자열 URL이나 로그에 삽입하지 않는다."""
    env = os.environ if config is None else config
    if os.name == "nt":
        import shutil
        if not shutil.which("libpq.dll"):
            for major in (15, 16):
                folder = Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "PostgreSQL" / str(major) / "bin"
                if (folder/"libpq.dll").is_file():
                    os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
                    break
    if env.get("DB_SCHEMA", "public") != "public":
        raise ValueError("기본 스키마 public 설정을 확인하세요.")
    url = URL.create("postgresql+psycopg", username=env.get("DB_USER", "postgres"),
                     password=env.get("DB_PASSWORD") or None, host=env.get("DB_HOST", "localhost"),
                     port=int(env.get("DB_PORT", "5432")), database=env.get("DB_NAME", "RA-Free"))
    return create_engine(url, poolclass=NullPool, hide_parameters=True,
                         connect_args={"connect_timeout": 5, "options": "-c search_path=public"})


def inspect_schema(engine):
    """테이블 정의와 서버 정보만 읽는다."""
    with engine.connect() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        version, name, schema = db.execute(text(
            "SELECT current_setting('server_version'), current_database(), current_schema()")).one()
        rows = db.execute(text("""SELECT table_schema,table_name FROM information_schema.tables
            WHERE table_schema IN ('public','ra_free') AND table_type='BASE TABLE' ORDER BY table_name"""))
        return version, name, schema, list(rows)


def dump(folder, target=None):
    """운영 DB를 pg_dump 사용자 지정 형식으로 백업한다. 비밀번호는 인자에 넣지 않는다."""
    from datetime import datetime, timezone
    import shutil
    import subprocess
    engine = connect_engine()
    with engine.connect() as conn:
        major = conn.dialect.server_version_info[0]
    installation = Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "PostgreSQL" / str(major) / "bin"
    binary = installation/"pg_dump.exe"
    program = str(binary) if binary.is_file() else shutil.which("pg_dump")
    if not program:
        raise RuntimeError("pg_dump를 찾지 못했습니다.")
    folder.mkdir(parents=True,exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = target or folder / f"RA-Free-{stamp}.dump"
    url = engine.url
    with path.open("xb") as out:
        try:
            subprocess.run([program, "-w", "-Fc", "-h", url.host, "-p", str(url.port),
                            "-U", url.username, "-d", url.database], check=True, stdout=out,
                            env=dict(os.environ,PGPASSWORD=url.password or ""))
        except BaseException:
            out.close()
            path.unlink(missing_ok=True)
            raise
    return path


if __name__ == "__main__":
    from main import load_env
    load_env()
    try:
        version, name, schema, tables = inspect_schema(connect_engine())
        print(version, name, schema, tables)
    except Exception as exc:
        raise SystemExit(f"PostgreSQL 연결 실패 ({type(exc).__name__}). 포트, 계정, 비밀번호 및 DB 이름을 확인하세요.") from None
