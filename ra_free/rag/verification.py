"""현재 파일 검증과 출처 미리보기가 동일한 경로 검사를 사용한다."""
from hashlib import sha256
from pathlib import Path
from stat import S_ISREG

from .scanner import byte_limit, safe_path


def read_verified(folder, relative):
    """루트 밖, 링크, 권한 오류는 변경이나 삭제로 단정하지 않는다."""
    root, path = Path(folder), Path(relative)
    if not root.is_absolute() or path.anchor or ".." in path.parts or ":" in relative:
        return "unavailable", None
    try:
        if not root.is_dir() or not safe_path(root, root):
            return "unavailable", None
        file = root
        for part in path.parts:
            file = file / part
            if not safe_path(root, file):
                return "unavailable", None
        info = file.stat()
        if not S_ISREG(info.st_mode):
            return "unavailable", None
        if info.st_size > byte_limit(file):
            return "changed", None
        with file.open("rb") as stream:
            data = stream.read(byte_limit(file) + 1)
        return "read", data
    except FileNotFoundError:
        return "missing", None
    except (ValueError, OSError, RuntimeError):
        return "unavailable", None


def file_state(folder, relative):
    """대화 이력에는 원문 대신 비교에 필요한 해시만 반환한다."""
    state, data = read_verified(folder, relative)
    return ("unavailable", sha256(data).hexdigest()) if data is not None else (state, None)
