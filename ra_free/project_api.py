from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from .rag import index
from .rag import hybrid


# 등록할 프로젝트 폴더의 전체 경로와 선택적 이름을 검증한다.
class NewProject(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    path: str = Field(min_length=1, max_length=1000)
    name: str | None = Field(default=None, max_length=100)


# 로컬 프로젝트 등록, 파일 색인과 검색 확인 API를 제공한다.
def router(path):
    routes = APIRouter(prefix="/api/projects", tags=["프로젝트"])

    # 프로젝트 오류를 다른 경로와 같은 HTTP 코드로 바꾼다.
    def guarded(work, *args):
        try:
            return work(path, *args)
        except LookupError as exc:
            raise HTTPException(404, "프로젝트가 없습니다.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    # 프로젝트별 색인 상태를 경로 없이 반환한다.
    @routes.get("")
    def listing():
        return index.projects(path)

    # 폴더를 등록하고 바로 색인한다.
    @routes.post("", status_code=201)
    def create(body: NewProject):
        key = guarded(index.register, body.path, body.name)
        return dict(project_id=key, **guarded(index.refresh, key))

    # 변경된 파일을 즉시 다시 색인한다.
    @routes.post("/{project_id}/index")
    def refresh(project_id: int):
        return guarded(index.refresh, project_id)

    # 대화 기록은 유지하고 저장된 파일 내용만 삭제한다.
    @routes.delete("/{project_id}/index", status_code=204)
    def clear(project_id: int):
        guarded(index.clear, project_id)
        return Response(status_code=204)

    # 채팅 모델 호출 없이 현재 색인을 검색한다.
    @routes.get("/{project_id}/search")
    def search(project_id: int, q: str = Query(min_length=1, max_length=1000),
               mode: Literal["hybrid", "keyword"] = "hybrid"):
        guarded(index.project_root, project_id)
        return [dict(path=r["path"], start=r["start_line"], end=r["end_line"],
                     content=r["content"], score=r["score"], sources=r["sources"])
                for r in hybrid.search(path, project_id, q, mode=mode)]

    return routes
