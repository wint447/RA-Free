from sqlalchemy.dialects.sqlite import insert
from ..models import Project


# 기존 프로젝트의 사용자 지침을 유지하며 새 경로만 등록한다.
def register(db, name, root_path):
    db.execute(insert(Project).values(name=name, root_path=root_path)
               .on_conflict_do_nothing(index_elements=["root_path"]))
