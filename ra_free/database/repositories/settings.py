from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from ..models import Setting


# 사용자가 설정한 값이 있으면 유지한다.
def default(db, key, value):
    db.execute(insert(Setting).values(key=key, value=value)
               .on_conflict_do_nothing(index_elements=["key"]))


# 저장된 값을 조회하며 없으면 None을 반환한다.
def get(db, key):
    return db.scalar(select(Setting.value).where(Setting.key == key))


# 사용자가 선택한 값으로 등록하거나 교체한다.
def put(db, key, value):
    db.execute(insert(Setting).values(key=key, value=value)
               .on_conflict_do_update(index_elements=["key"], set_=dict(value=value)))


# 사용자가 선택한 값을 지워 기본 설정으로 되돌린다.
def remove(db, key):
    db.execute(delete(Setting).where(Setting.key == key))


HISTORY_SIZE = select(Setting.value).where(Setting.key == "history_turns")


# 모델에 전달할 대화 수를 1~100회로 제한한다.
def history_turns(db):
    value = db.scalar(HISTORY_SIZE)
    return max(1, min(100, int(value))) if value else 10
