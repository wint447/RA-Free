from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from ..models import Setting


# 사용자가 설정한 값이 있으면 유지한다.
def default(db, key, value):
    db.execute(insert(Setting).values(key=key, value=value)
               .on_conflict_do_nothing(index_elements=["key"]))


HISTORY_SIZE = select(Setting.value).where(Setting.key == "history_turns")


# 모델에 전달할 대화 수를 1~100회로 제한한다.
def history_turns(db):
    value = db.scalar(HISTORY_SIZE)
    return max(1, min(100, int(value))) if value else 10
