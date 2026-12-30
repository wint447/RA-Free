from ..dialect import insert
from ..models import Provider


# 제공자 코드가 없는 경우에만 기본 정보를 생성한다.
def register(db, code, local):
    db.execute(insert(db, Provider).values(code=code, is_local=bool(local))
               .on_conflict_do_nothing(index_elements=["code"]))
