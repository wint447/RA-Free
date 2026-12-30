"""변경안 번호로 DB에 보관한 원본과 현재 프로젝트 파일을 대조한다."""
import json
from types import SimpleNamespace

from sqlalchemy.orm import Session

from ..database import db_engine
from ..database.models import ToolCall
from ..rag.index import project_root
from ..rag.scanner import safe_path
from pathlib import Path
from .files import load
from .registry import load as settings


def check_preview(db, project_id, preview_id):
    """검사 시점의 상태만 반환한다. 이후 실제 적용 직전에도 다시 검사해야 한다."""
    def result(state, message):
        return dict(state=state, unchanged=state == "unchanged", message=message)

    invalid = result("invalid", "이 프로젝트의 변경안을 찾을 수 없습니다. 미리보기를 다시 만드세요.")
    if any(type(n) is not int or not 0 < n < 2**63 for n in (project_id, preview_id)):
        return invalid
    enabled, disabled = settings(db)
    if not enabled or disabled.intersection({"read_file", "preview_edit"}):
        return result("disabled", "파일 읽기 또는 변경 미리보기가 꺼져 있습니다.")
    with Session(db_engine(db)) as session:
        row = session.get(ToolCall, preview_id)
        if not row or row.name != "preview_edit" or row.status != "COMPLETED":
            return invalid
        try:
            saved = json.loads(row.arguments)
        except (ValueError, TypeError):
            return invalid
    if not isinstance(saved, dict) or saved.get("project_id") != project_id:
        return invalid
    path = saved.get("path")
    if not isinstance(path, str) or not saved.get("sha256"):
        return invalid
    scope = SimpleNamespace(path=db, project_id=project_id, check=lambda: None)
    try:
        # 같은 이름의 다른 파일로 대체하지 않는다. 현재 제외 규칙과 접근 권한도 검사한다.
        actual, digest, _ = load(scope, path, exact=True)
    except (ValueError, LookupError, OSError, RuntimeError):
        try:
            root = project_root(db, project_id)
            # 제외된 파일은 열지 않고 경로만 확인한다. 링크 뒤의 경로는 따라가지 않는다.
            if root.is_dir() and safe_path(root, root):
                current = root
                for part in Path(path).parts:
                    current = current / part
                    if not safe_path(root, current):
                        break
        except FileNotFoundError:
            return result("missing", "원본 파일이 삭제되거나 이동했습니다.")
        except (LookupError, OSError, RuntimeError, ValueError):
            pass
        return result("unavailable", "경로 또는 읽기 권한을 확인할 수 없습니다. 제외된 파일도 검사할 수 없습니다.")
    if actual != path or digest != saved["sha256"]:
        return result("changed", f"{path} 원본이 변경됐습니다. 새 미리보기를 만드세요.")
    return result("unchanged", f"{path} 검사 시점에 원본과 일치합니다.")
