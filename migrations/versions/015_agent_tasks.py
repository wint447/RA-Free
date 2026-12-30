"""단일 Agent 작업 상태와 실행 기록을 추가한다."""
from alembic import op

revision = "015"
down_revision = "014"


def upgrade():
    # SQLite 복합 외래키가 참조하는 키를 먼저 등록한다.
    op.execute("CREATE UNIQUE INDEX run_project_request ON generation_runs(project_id,request_id)")
    op.execute("CREATE UNIQUE INDEX tool_request_id ON tool_calls(request_id,id)")
    op.execute("""CREATE TABLE agent_tasks (
    id INTEGER NOT NULL,
    project_id INTEGER NOT NULL,
    session TEXT NOT NULL,
    goal TEXT NOT NULL,
    mode TEXT DEFAULT 'agent' NOT NULL,
    provider TEXT DEFAULT 'ollama' NOT NULL,
    model TEXT NOT NULL,
    state TEXT DEFAULT 'PLANNING' NOT NULL,
    version INTEGER DEFAULT '0' NOT NULL,
    target_path TEXT,
    start_line INTEGER,
    end_line INTEGER,
    base_hash TEXT,
    plan_json JSON NOT NULL,
    limits_json JSON NOT NULL,
    active_ms INTEGER DEFAULT '0' NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (project_id, id),
    CHECK (mode IN ('agent','plan')),
    CHECK (length(trim(goal))>0 AND version>=0 AND active_ms>=0),
    CHECK (state IN ('PLANNING','WAIT_PLAN','PROPOSING','WAIT_EDIT','APPLYING','WAIT_COMMAND','VERIFYING','ANALYZING','INTERRUPTED','BLOCKED','DONE','PARTIAL','CANCELLED','FAILED')),
    CHECK ((start_line IS NULL AND end_line IS NULL) OR (target_path IS NOT NULL AND start_line IS NOT NULL AND end_line IS NOT NULL AND start_line>0 AND end_line>=start_line)),
    FOREIGN KEY(project_id) REFERENCES projects (id),
    FOREIGN KEY(provider) REFERENCES providers (code)
)""")
    op.execute("""CREATE INDEX agent_project_history ON agent_tasks (project_id, updated_at, id)""")
    op.execute("""CREATE UNIQUE INDEX one_active_agent ON agent_tasks (project_id) WHERE mode='agent' AND state NOT IN ('DONE','PARTIAL','CANCELLED','FAILED')""")
    op.execute("""CREATE TABLE agent_steps (
    id INTEGER NOT NULL,
    project_id INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    attempt INTEGER DEFAULT '1' NOT NULL,
    kind TEXT NOT NULL,
    state TEXT NOT NULL,
    operation_id CHAR(32) NOT NULL,
    request_id TEXT,
    preview_id INTEGER,
    before_hash TEXT,
    after_hash TEXT,
    command_kind TEXT,
    exit_code INTEGER,
    verification_state TEXT,
    error_code TEXT,
    started_at DATETIME,
    finished_at DATETIME,
    PRIMARY KEY (id),
    UNIQUE (task_id, sequence),
    FOREIGN KEY(project_id, task_id) REFERENCES agent_tasks (project_id, id),
    FOREIGN KEY(project_id, request_id) REFERENCES generation_runs (project_id, request_id),
    FOREIGN KEY(request_id, preview_id) REFERENCES tool_calls (request_id, id),
    CHECK (sequence>0 AND attempt>0),
    CHECK (preview_id IS NULL OR request_id IS NOT NULL),
    CHECK (verification_state <> 'passed' OR (exit_code IS NOT NULL AND exit_code=0)),
    CHECK (state IN ('PENDING','WAITING','RUNNING','COMPLETED','CANCELLED','FAILED','INTERRUPTED','SKIPPED')),
    UNIQUE (operation_id)
)""")
    op.execute("""CREATE INDEX agent_request ON agent_steps (request_id, preview_id)""")

def downgrade():
    raise RuntimeError("작업 기록 보존을 위해 백업 복원만 지원합니다.")
