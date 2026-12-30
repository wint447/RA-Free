-- SQLite 014 원본 구조 비교용. 빈 파일에만 실행한다. PostgreSQL용은 docs/sql/schema.sql이다.
-- FTS5 내부 테이블은 가상 테이블을 만들 때 SQLite가 생성한다. 개인 데이터는 포함하지 않는다.
PRAGMA foreign_keys=ON;
BEGIN;
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

CREATE TABLE projects (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, root_path TEXT NOT NULL UNIQUE,
 system_prompt TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE providers (
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, is_local INTEGER NOT NULL CHECK(is_local IN (0,1))
);

CREATE TABLE models (
 id INTEGER PRIMARY KEY, provider_id INTEGER NOT NULL REFERENCES providers(id),
 name TEXT NOT NULL, UNIQUE(provider_id,name)
);

CREATE TABLE sessions (
 id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id),
 model_id INTEGER NOT NULL REFERENCES models(id), title TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX session_scope ON sessions(model_id,title,coalesce(project_id,0));

CREATE TABLE messages (
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id),
 role TEXT NOT NULL CHECK(role IN ('user','assistant','system','tool')),
 content TEXT NOT NULL, reply_to INTEGER UNIQUE,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, model_id INTEGER REFERENCES models(id),
 UNIQUE(session_id,id), FOREIGN KEY(session_id,reply_to) REFERENCES messages(session_id,id)
);

CREATE INDEX message_history ON messages(session_id,role,id);

CREATE TABLE usage_logs (
 id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
 duration_ms INTEGER NOT NULL CHECK(duration_ms>=0), input_tokens INTEGER, output_tokens INTEGER,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE settings (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL);

CREATE TABLE "memories" (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scope TEXT NOT NULL DEFAULT 'session',
        session_id INTEGER REFERENCES sessions(id),
        project_id INTEGER REFERENCES projects(id),
        content TEXT NOT NULL,
        importance INTEGER NOT NULL DEFAULT 5 CHECK(importance BETWEEN 1 AND 10),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK ((scope='user' AND session_id IS NULL AND project_id IS NULL)
            OR (scope='project' AND session_id IS NULL AND project_id IS NOT NULL)
            OR (scope='session' AND session_id IS NOT NULL AND project_id IS NULL))
    );

CREATE INDEX memory_scope ON memories(session_id,importance);

CREATE INDEX memory_project ON memories(scope,project_id,importance);

CREATE TABLE system_prompts (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, content TEXT NOT NULL,
        session_id INTEGER UNIQUE REFERENCES sessions(id),
        CHECK ((scope IN ('system','user') AND session_id IS NULL)
            OR (scope='session' AND session_id IS NOT NULL)));

CREATE UNIQUE INDEX prompt_global ON system_prompts(scope) WHERE session_id IS NULL;

CREATE TABLE model_settings (
        model_id INTEGER PRIMARY KEY REFERENCES models(id),
        context_tokens INTEGER NOT NULL DEFAULT 4096,
        output_tokens INTEGER NOT NULL DEFAULT 1024, max_context INTEGER CHECK(max_context > 0), token_scale REAL NOT NULL DEFAULT 1.0 CHECK(token_scale > 0), digest TEXT,
        CHECK (output_tokens > 0 AND context_tokens >= output_tokens + 256));

CREATE TABLE conversation_summaries (
        session_id INTEGER PRIMARY KEY REFERENCES sessions(id),
        through_id INTEGER NOT NULL, content TEXT NOT NULL,
        FOREIGN KEY(session_id,through_id) REFERENCES messages(session_id,id));

CREATE TABLE context_logs (
        message_id INTEGER PRIMARY KEY REFERENCES messages(id),
        estimated_input INTEGER NOT NULL, output_budget INTEGER NOT NULL,
        context_limit INTEGER NOT NULL, history_pairs INTEGER NOT NULL,
        memory_count INTEGER NOT NULL, compressed INTEGER NOT NULL, source_count INTEGER NOT NULL DEFAULT 0);

CREATE TABLE generation_runs (
        request_id TEXT PRIMARY KEY NOT NULL, owner_pid INTEGER NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, session TEXT NOT NULL,
        project_id INTEGER REFERENCES projects(id), mode TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN
            ('PENDING','GENERATING','COMPLETED','CANCELLED','FAILED','INTERRUPTED')),
        message_id INTEGER UNIQUE REFERENCES messages(id),
        partial TEXT, error_code TEXT, finish_reason TEXT,
        first_token_ms INTEGER, total_duration_ms INTEGER,
        load_ms INTEGER, prompt_eval_ms INTEGER, generation_ms INTEGER,
        input_tokens INTEGER, output_tokens INTEGER,
        prompt_tokens_per_second REAL, tokens_per_second REAL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    , reserved_cost REAL CHECK(reserved_cost >= 0));

CREATE INDEX run_status ON generation_runs(status,created_at);

CREATE TABLE project_files (
        id INTEGER PRIMARY KEY NOT NULL,
        project_id INTEGER NOT NULL REFERENCES projects(id),
        path TEXT NOT NULL, size INTEGER NOT NULL, mtime INTEGER NOT NULL, sha256 TEXT,
        UNIQUE(project_id, path)
    );

CREATE TABLE file_chunks (
        id INTEGER PRIMARY KEY NOT NULL,
        file_id INTEGER NOT NULL REFERENCES project_files(id) ON DELETE CASCADE,
        start_line INTEGER NOT NULL, end_line INTEGER NOT NULL, content TEXT NOT NULL
    );

CREATE INDEX chunk_file ON file_chunks(file_id);

CREATE VIRTUAL TABLE chunk_search USING fts5(
        path, body, tokenize="unicode61 remove_diacritics 0 tokenchars '_'");

CREATE TABLE chunk_embeddings (
        chunk_id INTEGER PRIMARY KEY NOT NULL REFERENCES file_chunks(id) ON DELETE CASCADE,
        model TEXT NOT NULL, digest TEXT NOT NULL, dimensions INTEGER NOT NULL,
        input_hash TEXT NOT NULL, vector BLOB NOT NULL,
        CHECK(dimensions > 0 AND typeof(vector)='blob' AND length(vector)=dimensions*4)
    );

CREATE TABLE document_skips (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        path TEXT NOT NULL, sha256 TEXT NOT NULL, reason TEXT NOT NULL,
        PRIMARY KEY(project_id, path)
    );

CREATE TABLE tool_calls (
        id INTEGER PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES generation_runs(request_id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL,
        name TEXT NOT NULL,
        access TEXT,
        status TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','FAILED','DENIED','CANCELLED')),
        error_code TEXT,
        arguments TEXT NOT NULL,
        duration_ms INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(request_id, sequence));

CREATE TABLE "answer_sources" (
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK(position > 0),
        path TEXT NOT NULL,
        start_line INTEGER NOT NULL CHECK(start_line > 0),
        end_line INTEGER NOT NULL CHECK(end_line >= start_line),
        method TEXT NOT NULL CHECK(method IN ('keyword','vector','hybrid','file')),
        sha256 TEXT,
        PRIMARY KEY(message_id, position));

INSERT INTO alembic_version(version_num) VALUES ('014');
INSERT INTO providers(code,is_local) VALUES ('ollama',1),('openai',0),('anthropic',0),('gemini',0);
INSERT INTO models(provider_id,name) SELECT id,'qwen3:4b-instruct' FROM providers WHERE code='ollama';
INSERT INTO model_settings(model_id) SELECT id FROM models WHERE name='qwen3:4b-instruct';
INSERT INTO projects(name,root_path) VALUES ('RA-Free','R:\project\RA\RA-Free');
INSERT INTO settings(key,value) VALUES ('history_turns','10');
COMMIT;
PRAGMA foreign_key_check;
PRAGMA integrity_check;
