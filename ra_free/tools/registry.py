"""사용할 수 있는 도구를 이름, 설명, 입출력 스키마, 권한과 함께 등록한다."""
from collections.abc import Callable
from dataclasses import dataclass
import json
import re

from sqlalchemy.orm import Session

from ..database import db_engine, repository
from ..database.repositories import settings as store

# 권한 종류. none은 자동 허용, read는 사용자가 선택한 프로젝트 안에서만 자동 허용하고 나머지는 승인이 필요하다.
ACCESS = {"none": "부작용 없음", "read": "파일 읽기", "write": "파일 변경", "execute": "명령 실행"}
PERMISSION = {"none": "자동 허용", "read": "선택한 프로젝트에서만 자동 허용"}
ENABLED, DISABLED = "tools_enabled", "tools_disabled"


# 도구 하나의 정의. run은 검증된 인자를, show는 화면에 표시할 인자와 결과를 받는다.
@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    description: str
    parameters: dict
    returns: dict
    run: Callable
    show: Callable
    access: str = "none"

    # 잘못된 정의는 모델에 전달하기 전에 개발 단계에서 막는다.
    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", self.name) or self.access not in ACCESS:
            raise ValueError("도구 이름이나 권한 정의를 확인하세요.")
        if self.parameters.get("type") != "object" or self.returns.get("type") != "object":
            raise ValueError("도구의 입력과 출력은 object 스키마여야 합니다.")

    # Ollama에 전달할 형식으로 바꾼다.
    def definition(self):
        return dict(type="function", function=dict(name=self.name, description=self.description,
                                                   parameters=self.parameters))


# 이름이 겹치지 않는 도구만 순서대로 보관한다.
class Registry:
    # 전달받은 도구를 등록한다.
    def __init__(self, *tools):
        self.tools = {}
        for tool in tools:
            self.add(tool)

    # 이미 있는 이름을 다른 동작으로 바꾸지 못하게 한다.
    def add(self, tool):
        if tool.name in self.tools:
            raise ValueError("이미 등록된 도구 이름입니다.")
        self.tools[tool.name] = tool

    # 저장된 사용 여부를 반영하고 프로젝트를 선택하지 않았으면 파일 도구를 뺀다.
    def active(self, path, project_id=None):
        enabled, disabled = load(path)
        return [tool for tool in self.tools.values() if enabled and tool.name not in disabled
                and (tool.name != "preview_edit" or "read_file" not in disabled)
                and (tool.access != "read" or project_id is not None)]

    # 도구 목록과 권한, 사용 여부를 반환한다.
    def overview(self, path):
        enabled, disabled = load(path)
        return dict(enabled=enabled, tools=[
            dict(name=t.name, label=t.label, description=t.description, access=t.access,
                 permission=PERMISSION.get(t.access, "실행 전 승인"), enabled=t.name not in disabled)
            for t in self.tools.values()])

    # 전체 또는 도구 하나의 사용 여부를 저장한다.
    def switch(self, path, enabled, name=None):
        if type(enabled) is not bool:
            raise ValueError("사용 여부를 확인하세요.")
        if name is not None and name not in self.tools:
            raise LookupError("등록되지 않은 도구입니다. /tools로 이름을 확인하세요.")
        repository.ensure_ready(path)
        with Session(db_engine(path)) as db, db.begin():
            if name is None:
                store.put(db, ENABLED, "1" if enabled else "0")
            else:
                names = set(json.loads(store.get(db, DISABLED) or "[]")) - {name}
                store.put(db, DISABLED, json.dumps(sorted(names if enabled else names | {name})))


# 저장한 설정을 읽으며 기본값은 모두 사용이다.
def load(path):
    repository.ensure_ready(path)
    with db_engine(path).connect() as db:
        return store.get(db, ENABLED) != "0", set(json.loads(store.get(db, DISABLED) or "[]"))
