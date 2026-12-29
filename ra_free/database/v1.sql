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
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(session_id,id), FOREIGN KEY(session_id,reply_to) REFERENCES messages(session_id,id)
);
CREATE INDEX message_history ON messages(session_id,role,id);
CREATE TABLE memories (
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id),
 content TEXT NOT NULL, importance INTEGER NOT NULL DEFAULT 5 CHECK(importance BETWEEN 1 AND 10),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX memory_scope ON memories(session_id,importance);
CREATE TABLE usage_logs (
 id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
 duration_ms INTEGER NOT NULL CHECK(duration_ms>=0), input_tokens INTEGER, output_tokens INTEGER,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE settings (key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL);
