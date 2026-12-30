from __future__ import annotations

from datetime import datetime
from uuid import uuid4
from sqlalchemy import JSON, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import (
    CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Text,
    UniqueConstraint, func, text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# SQLite의 문자열 컬럼과 ORM의 str 속성을 연결한다.
class Base(DeclarativeBase):
    type_annotation_map = {str: Text}


# DB가 자동으로 기록하는 생성 시각을 공유한다.
class Created:
    created_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())


# 프로젝트별 경로와 기본 지침을 관리한다.
class Project(Created, Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    root_path: Mapped[str] = mapped_column(unique=True)
    system_prompt: Mapped[str] = mapped_column(server_default="")
    memories: Mapped[list[Memory]] = relationship(back_populates="project")
    sessions: Mapped[list[Conversation]] = relationship(back_populates="project")


# 로컬 또는 외부 AI 제공자와 소속 모델을 연결한다.
class Provider(Base):
    __tablename__ = "providers"
    __table_args__ = (CheckConstraint("is_local IN (0,1)"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(unique=True)
    is_local: Mapped[bool]
    models: Mapped[list[AIModel]] = relationship(back_populates="provider")


# 제공자 안에서 모델 이름을 고유하게 관리한다.
class AIModel(Base):
    __tablename__ = "models"
    __table_args__ = (UniqueConstraint("provider_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id"))
    name: Mapped[str]
    provider: Mapped[Provider] = relationship(back_populates="models")
    sessions: Mapped[list[Conversation]] = relationship(back_populates="model")


# 모델과 선택적 프로젝트를 기준으로 대화방을 구분한다.
class Conversation(Created, Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"))
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id"))
    title: Mapped[str]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())
    project: Mapped[Project | None] = relationship(back_populates="sessions")
    model: Mapped[AIModel] = relationship(back_populates="sessions")
    messages: Mapped[list[Message]] = relationship(back_populates="session", order_by="Message.id")
    memories: Mapped[list[Memory]] = relationship(back_populates="session")
    __table_args__ = (Index("session_scope", model_id, "title", func.coalesce(project_id, text("0")), unique=True),)


# 같은 대화방의 질문과 답변을 연결하고 다른 대화방 참조를 차단한다.
class Message(Created, Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user','assistant','system','tool')"),
        UniqueConstraint("session_id", "id"),
        ForeignKeyConstraint(["session_id", "reply_to"], ["messages.session_id", "messages.id"]),
        Index("message_history", "session_id", "role", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("sessions.id"))
    role: Mapped[str]
    content: Mapped[str]
    reply_to: Mapped[int | None] = mapped_column(unique=True)
    model_id: Mapped[int | None] = mapped_column(ForeignKey("models.id"))
    session: Mapped[Conversation] = relationship(back_populates="messages")
    # id는 전체 메시지에서 고유하다. 이 관계는 reply_to만 갱신한다.
    question: Mapped[Message | None] = relationship(
        primaryjoin="foreign(Message.reply_to) == remote(Message.id)", back_populates="answer")
    answer: Mapped[Message | None] = relationship(
        primaryjoin="Message.id == remote(foreign(Message.reply_to))", back_populates="question")
    usage: Mapped[Usage | None] = relationship(back_populates="message")


# 개인, 프로젝트, 대화방 중 정확히 한 범위에 기억을 저장한다.
class Memory(Created, Base):
    __tablename__ = "memories"
    __table_args__ = (CheckConstraint("importance BETWEEN 1 AND 10"),
                      CheckConstraint("""(scope='user' AND session_id IS NULL AND project_id IS NULL)
                        OR (scope='project' AND session_id IS NULL AND project_id IS NOT NULL)
                        OR (scope='session' AND session_id IS NOT NULL AND project_id IS NULL)"""),
                      Index("memory_project", "scope", "project_id", "importance"),
                      Index("memory_scope", "session_id", "importance"),
                      {"sqlite_autoincrement": True})
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(server_default="session")
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"))
    project: Mapped[Project | None] = relationship(back_populates="memories")
    content: Mapped[str]
    importance: Mapped[int] = mapped_column(server_default="5")
    session: Mapped[Conversation | None] = relationship(back_populates="memories")


# 답변별 소요 시간과 선택적 토큰 수를 저장한다.
class Usage(Created, Base):
    __tablename__ = "usage_logs"
    __table_args__ = (CheckConstraint("duration_ms >= 0"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), unique=True)
    duration_ms: Mapped[int]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    message: Mapped[Message] = relationship(back_populates="usage")


# 전체 앱에서 공유하는 설정을 키와 값으로 저장한다.
class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str]


# 로컬 공통, 개인, 대화방 지침을 저장한다.
class SystemPrompt(Base):
    __tablename__ = "system_prompts"
    __table_args__ = (Index("prompt_global", "scope", unique=True, sqlite_where=text("session_id IS NULL")),
                      CheckConstraint("""(scope IN ('system','user') AND session_id IS NULL)
                        OR (scope='session' AND session_id IS NOT NULL)"""))
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str]
    content: Mapped[str]
    session_id: Mapped[int | None] = mapped_column(ForeignKey("sessions.id"), unique=True)


# 모델별 전체 컨텍스트와 응답 상한을 지정한다.
class ModelSettings(Base):
    __tablename__ = "model_settings"
    __table_args__ = (CheckConstraint("output_tokens > 0 AND context_tokens >= output_tokens + 256"),)
    model_id: Mapped[int] = mapped_column(ForeignKey("models.id"), primary_key=True)
    context_tokens: Mapped[int] = mapped_column(server_default="4096")
    output_tokens: Mapped[int] = mapped_column(server_default="1024")
    max_context: Mapped[int | None]
    token_scale: Mapped[float] = mapped_column(server_default="1.0")
    digest: Mapped[str | None]


# 같은 대화방에서 마지막으로 압축한 질문과 요약을 보관한다.
class Summary(Base):
    __tablename__ = "conversation_summaries"
    __table_args__ = (ForeignKeyConstraint(["session_id", "through_id"], ["messages.session_id", "messages.id"]),)
    session_id: Mapped[int] = mapped_column(ForeignKey("sessions.id"), primary_key=True)
    through_id: Mapped[int]
    content: Mapped[str]


# 원문 없이 요청별 컨텍스트 구성 통계를 보관한다.
class ContextLog(Base):
    __tablename__ = "context_logs"
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    estimated_input: Mapped[int]
    output_budget: Mapped[int]
    context_limit: Mapped[int]
    history_pairs: Mapped[int]
    memory_count: Mapped[int]
    compressed: Mapped[int]
    source_count: Mapped[int] = mapped_column(server_default="0")


# 색인한 프로젝트 파일의 상대 경로와 변경 확인용 상태를 보관한다.
class ProjectFile(Base):
    __tablename__ = "project_files"
    __table_args__ = (UniqueConstraint("project_id", "path"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    path: Mapped[str]
    size: Mapped[int]
    mtime: Mapped[int]
    sha256: Mapped[str | None]


# 검색 결과로 전달할 파일 조각과 원본 줄 번호를 보관한다. 검색어는 chunk_search에 저장한다.
class FileChunk(Base):
    __tablename__ = "file_chunks"
    __table_args__ = (Index("chunk_file", "file_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("project_files.id", ondelete="CASCADE"))
    start_line: Mapped[int]
    end_line: Mapped[int]
    content: Mapped[str]


# 완료된 답변은 메시지 ID로 참조하고 중단된 내용은 별도로 보관한다.
class GenerationRun(Created, Base):
    __tablename__ = "generation_runs"
    __table_args__ = (Index("run_status", "status", "created_at"),
                      CheckConstraint("status IN ('PENDING','GENERATING','COMPLETED','CANCELLED','FAILED','INTERRUPTED')"))
    request_id: Mapped[str] = mapped_column(primary_key=True)
    owner_pid: Mapped[int]
    provider: Mapped[str]
    model: Mapped[str]
    session: Mapped[str]
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"))
    mode: Mapped[str]
    status: Mapped[str]
    message_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"), unique=True)
    partial: Mapped[str | None]
    error_code: Mapped[str | None]
    finish_reason: Mapped[str | None]
    first_token_ms: Mapped[int | None]
    total_duration_ms: Mapped[int | None]
    load_ms: Mapped[int | None]
    prompt_eval_ms: Mapped[int | None]
    generation_ms: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    prompt_tokens_per_second: Mapped[float | None]
    tokens_per_second: Mapped[float | None]
    reserved_cost: Mapped[float | None]


# 모델이 요청한 도구의 권한 판정과 실행 결과를 남긴다.
class ToolCall(Created, Base):
    __tablename__ = "tool_calls"
    __table_args__ = (UniqueConstraint("request_id", "sequence"),
                      CheckConstraint("status IN ('RUNNING','COMPLETED','FAILED','DENIED','CANCELLED')"))
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("generation_runs.request_id", ondelete="CASCADE"))
    sequence: Mapped[int]
    name: Mapped[str]
    access: Mapped[str | None]
    status: Mapped[str]
    error_code: Mapped[str | None]
    arguments: Mapped[str]
    duration_ms: Mapped[int | None]


# 조각당 한 모델의 벡터만 보관하고 원문 삭제 시 함께 제거한다.
class ChunkEmbedding(Base):
    __tablename__ = "chunk_embeddings"
    __table_args__ = (CheckConstraint(
        "dimensions > 0 AND typeof(vector)='blob' AND length(vector)=dimensions*4"),)
    chunk_id: Mapped[int] = mapped_column(ForeignKey("file_chunks.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str]
    digest: Mapped[str]
    dimensions: Mapped[int]
    input_hash: Mapped[str]
    vector: Mapped[bytes]


# 파일·조각 ID는 갱신 시 바뀌므로 당시 경로와 줄 범위를 답변에 직접 연결한다.
class AnswerSource(Base):
    __tablename__ = "answer_sources"
    __table_args__ = (CheckConstraint("position > 0"), CheckConstraint("start_line > 0"),
                      CheckConstraint("end_line >= start_line"),
                      CheckConstraint("method IN ('keyword','vector','hybrid','file')"))
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str]
    start_line: Mapped[int]
    end_line: Mapped[int]
    method: Mapped[str]
    sha256: Mapped[str | None]


# 문서 내용은 저장하지 않고 자동 재시도를 생략할 기준만 보관한다.
class DocumentSkip(Base):
    __tablename__ = "document_skips"
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    path: Mapped[str] = mapped_column(primary_key=True)
    sha256: Mapped[str]
    reason: Mapped[str]

# 한 사용자 목표의 범위, 현재 단계와 낙관적 잠금 버전을 보관한다.
class AgentTask(Created, Base):
    __tablename__ = "agent_tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "id"),
        CheckConstraint("mode IN ('agent','plan')"),
        CheckConstraint("length(trim(goal))>0 AND version>=0 AND active_ms>=0"),
        CheckConstraint("state IN ('PLANNING','WAIT_PLAN','PROPOSING','WAIT_EDIT','APPLYING',"
                        "'WAIT_COMMAND','VERIFYING','ANALYZING','INTERRUPTED','BLOCKED','DONE','PARTIAL','CANCELLED','FAILED')"),
        CheckConstraint("(start_line IS NULL AND end_line IS NULL) OR (target_path IS NOT NULL AND "
                        "start_line IS NOT NULL AND end_line IS NOT NULL AND start_line>0 AND end_line>=start_line)"),
        Index("agent_project_history", "project_id", "updated_at", "id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    session: Mapped[str]
    goal: Mapped[str]
    mode: Mapped[str] = mapped_column(server_default="agent")
    provider: Mapped[str] = mapped_column(ForeignKey("providers.code"), server_default="ollama")
    model: Mapped[str]
    state: Mapped[str] = mapped_column(server_default="PLANNING")
    version: Mapped[int] = mapped_column(server_default="0")
    target_path: Mapped[str | None]
    start_line: Mapped[int | None]
    end_line: Mapped[int | None]
    base_hash: Mapped[str | None]
    plan_json: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=dict)
    limits_json: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    active_ms: Mapped[int] = mapped_column(server_default="0")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())


_active = text("mode='agent' AND state NOT IN ('DONE','PARTIAL','CANCELLED','FAILED')")
Index("one_active_agent", AgentTask.project_id, unique=True, sqlite_where=_active, postgresql_where=_active)


# 작업의 각 전이마다 원문과 승인 번호를 제외한 근거를 기록한다.
class AgentStep(Base):
    __tablename__ = "agent_steps"
    __table_args__ = (
        UniqueConstraint("task_id", "sequence"),
        ForeignKeyConstraint(["project_id","task_id"], ["agent_tasks.project_id","agent_tasks.id"]),
        ForeignKeyConstraint(["project_id","request_id"], ["generation_runs.project_id","generation_runs.request_id"]),
        ForeignKeyConstraint(["request_id","preview_id"], ["tool_calls.request_id","tool_calls.id"]),
        CheckConstraint("sequence>0 AND attempt>0"),
        CheckConstraint("preview_id IS NULL OR request_id IS NOT NULL"),
        CheckConstraint("verification_state <> 'passed' OR (exit_code IS NOT NULL AND exit_code=0)"),
        CheckConstraint("state IN ('PENDING','WAITING','RUNNING','COMPLETED','CANCELLED','FAILED','INTERRUPTED','SKIPPED')"),
        Index("agent_request","request_id","preview_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int]
    task_id: Mapped[int]
    sequence: Mapped[int]
    attempt: Mapped[int] = mapped_column(server_default="1")
    kind: Mapped[str]
    state: Mapped[str]
    operation_id: Mapped[str] = mapped_column(Uuid(as_uuid=False), unique=True, default=lambda: str(uuid4()))
    request_id: Mapped[str | None]
    preview_id: Mapped[int | None]
    before_hash: Mapped[str | None]
    after_hash: Mapped[str | None]
    command_kind: Mapped[str | None]
    exit_code: Mapped[int | None]
    verification_state: Mapped[str | None]
    error_code: Mapped[str | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
