# RA-Free PostgreSQL 신규 DB 구축

[PostgreSQL 설치 및 검증 통합 파일](sql/schema.sql) · [기존 SQLite 014 구조](schema-sqlite-014.sql)

신규 DB용 SQL이다. 기존 SQLite 데이터는 자동 복사되지 않는다. 이미 구축한 DB에 전체 스크립트를 다시 실행하지 않는다.

PostgreSQL 연결은 DB_NAME=RA-Free, DB_SCHEMA=public, DB_USER=postgres를 기준으로 한다. 실제 포트와 계정은 pgAdmin의 서버 연결 속성을 확인한다. 비밀번호는 .env에만 둔다. 기존 ra_free 스키마에 테이블이 있으면 새로 생성하지 말고 먼저 위치와 데이터를 확인한다.

## 1. pgAdmin에서 실행

1. PostgreSQL 서버의 postgres DB에 접속하고 Query Tool에서 아래 한 문장을 트랜잭션 밖에서 실행한다. 이미 빈 DB를 준비했다면 생략한다.

```sql
CREATE DATABASE "RA-Free" WITH TEMPLATE template0 ENCODING 'UTF8';
```

2. 새 RA-Free DB의 Query Tool에서 [docs/sql/schema.sql](sql/schema.sql)을 연다. 7절의 프로젝트 경로를 확인하고 선택 영역 없이 F5를 한 번 누른다.
3. 결과가 `RA-Free PostgreSQL checks passed`이고 `table_count`가 22인지 확인한다. 개체 트리의 Databases → RA-Free → Schemas → public → Tables를 새로 고친다.

검증에 실패하면 설치 전체를 커밋하지 않는다. 성공하면 검증용 행만 롤백하고 스키마와 기본 데이터를 저장한다. 검증에는 음수 ID를 사용해 실제 데이터의 ID 시퀀스를 유지한다.

이전 ra_free 스키마 또는 public에 projects 테이블이 있으면 생성이 중단된다. 오류 후 트랜잭션이 열린 경우 ROLLBACK을 실행하고 원인을 확인한다. 기존 스키마를 삭제하거나 이 파일을 업그레이드용으로 반복 실행하지 않는다.

## 2. Windows PowerShell로 실행하는 경우

pgAdmin에서 이미 실행했다면 생략한다. 아래는 프로젝트 루트에서 로컬 서버에 접속하는 예다. 계정과 포트는 실제 설치값으로 바꾼다.

```powershell
$psql = 'C:\Program Files\PostgreSQL\15\bin\psql.exe'
& $psql -X -h localhost -p 5432 -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'CREATE DATABASE \"RA-Free\" WITH TEMPLATE template0 ENCODING ''UTF8'';'
if ($LASTEXITCODE -ne 0) { throw 'DB 생성 실패' }
$env:PGCLIENTENCODING = 'UTF8'
& $psql -X -h localhost -p 5432 -U postgres -d "RA-Free" -v ON_ERROR_STOP=1 -f .\docs\sql\schema.sql
if ($LASTEXITCODE -ne 0) { throw '스키마 생성 실패' }
```

## 3. 설치 후 조회

```sql
SELECT table_name FROM information_schema.tables
WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name;

SELECT p.code, p.is_local, m.name, s.context_tokens, s.output_tokens
FROM public.providers p LEFT JOIN public.models m ON m.provider_id=p.id
LEFT JOIN public.model_settings s ON s.model_id=m.id ORDER BY p.id;

SELECT t.id, t.goal, t.state, t.version, s.sequence, s.kind, s.state AS step_state
FROM public.agent_tasks t LEFT JOIN public.agent_steps s ON s.task_id=t.id
ORDER BY t.id DESC, s.sequence;

-- 색인한 뒤 실제 프로젝트 번호로 조회한다.
SELECT * FROM public.search_chunks(1, '로그인 OR auth');
```

## 4. Python 연결

가상환경에서 프로젝트의 postgres 선택 의존성을 설치한다. Windows에서 순수 Python psycopg를 사용할 때는 PostgreSQL bin의 libpq.dll이 필요하다.
.env에서 DB_BACKEND=postgresql, DB_HOST=localhost, DB_PORT=5432, DB_NAME=RA-Free, DB_SCHEMA=public, DB_USER=postgres와 DB_PASSWORD를 설정한다.

프로젝트 루트에서 아래 명령으로 연결과 스키마를 확인한다.

    .\.venv\Scripts\python.exe -m ra_free.database.postgres

DB_BACKEND=sqlite를 선택하면 별도 파일 data/ra_free.db와 Alembic 015를 사용한다. 두 DB 사이에서 변경 사항은 동기화되지 않는다. PostgreSQL 백업은 pg_dump를 사용한다.
