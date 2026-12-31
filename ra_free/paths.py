"""프로그램 폴더와 사용자 데이터 폴더를 한곳에서 정한다. 개발 환경은 두 폴더가 같다."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


# 배포판은 AIPet.exe가 RA_DATA_DIR로 알려준 폴더에, 개발 환경은 프로젝트 폴더에 저장한다.
def locate(value):
    if not value:
        return False, ROOT / "data", ROOT / "logs", ROOT / ".env"
    data = Path(value)
    if not data.is_absolute():
        raise ValueError("RA_DATA_DIR는 전체 경로여야 합니다.")
    return True, data, data / "logs", data / ".env"


PACKAGED, DATA, LOGS, ENV = locate(os.getenv("RA_DATA_DIR"))
