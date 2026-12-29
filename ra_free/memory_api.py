from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator
from sqlalchemy.orm import Session
from .database import db_engine, repository
from .database.models import Conversation, Project
from .database.repositories import memories

Scope = Literal["user", "project", "session"]


# 범위에 맞는 ID 하나만 입력되었는지 검증한다.
class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    scope: Scope
    project_id: PositiveInt | None = None
    session_id: PositiveInt | None = None

    # 잘못된 범위 설정으로 세션 기억이 전체에 공유되는 것을 막는다.
    @model_validator(mode="after")
    def check_scope(self):
        if ((self.scope == "project") != (self.project_id is not None)
                or (self.scope == "session") != (self.session_id is not None)):
            raise ValueError("범위에 맞는 ID를 지정하세요.")
        return self


# 신규 기억의 본문과 중요도를 검증한다.
class NewMemory(Target):
    content: str = Field(min_length=1, max_length=500)
    importance: int = Field(default=5, ge=1, le=10)


# 본문과 중요도 중 입력한 값만 수정한다.
class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content: str | None = Field(default=None, min_length=1, max_length=500)
    importance: int | None = Field(default=None, ge=1, le=10)


# DB 객체에서 공개할 기억 필드만 반환한다.
class MemoryView(NewMemory):
    id: int


# 개인용 로컬 기억 관리 API를 등록한다.
def router(path):
    routes = APIRouter(prefix="/api/memories", tags=["기억"])

    # 요청별로 트랜잭션을 분리하고 커밋 후에도 응답 필드를 유지한다.
    def store():
        repository.ensure_ready(path)
        return Session(db_engine(path), expire_on_commit=False)

    # 프로젝트와 기존 로컬 대화방의 ID를 조회한다.
    @routes.get("/targets")
    def targets():
        with store() as db:
            return memories.targets(db)

    # 지정한 범위의 기억을 검색한다.
    @routes.get("", response_model=list[MemoryView])
    def listing(scope: Scope, project_id: PositiveInt | None = None,
                session_id: PositiveInt | None = None, q: str = "",
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        try:
            Target(scope=scope, project_id=project_id, session_id=session_id)
        except ValueError as exc:
            raise HTTPException(422, "범위에 맞는 ID를 지정하세요.") from exc
        with store() as db:
            return memories.listing(db, scope, project_id, session_id, q, limit, offset)

    # 기억을 명시적으로 등록하고 외부 모델의 대화방에는 등록하지 않는다.
    @routes.post("", status_code=201, response_model=MemoryView)
    def create(body: NewMemory):
        with store() as db, db.begin():
            if body.project_id and not db.get(Project, body.project_id):
                raise HTTPException(404, "프로젝트가 없습니다.")
            if body.session_id:
                room = db.get(Conversation, body.session_id)
                if not room or room.model.provider.code != "ollama":
                    raise HTTPException(404, "로컬 대화방이 없습니다.")
            return memories.add(db, body.model_dump())

    # 기존 기억의 범위를 유지하면서 본문 또는 중요도를 갱신한다.
    @routes.patch("/{key}", response_model=MemoryView)
    def update(key: int, body: Changes):
        values = body.model_dump(exclude_none=True)
        if not values:
            raise HTTPException(422, "수정할 값을 입력하세요.")
        with store() as db, db.begin():
            row = memories.change(db, key, values)
            if row is None:
                raise HTTPException(404, "기억이 없습니다.")
            return row

    # 원본 대화는 유지하고 지정한 기억만 삭제한다.
    @routes.delete("/{key}", status_code=204)
    def delete(key: int):
        with store() as db, db.begin():
            if memories.change(db, key) is None:
                raise HTTPException(404, "기억이 없습니다.")
        return Response(status_code=204)

    return routes
