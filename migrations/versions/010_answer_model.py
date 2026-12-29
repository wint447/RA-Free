"""답변마다 사용한 모델을 기록하고 로컬 대화방을 모델과 관계없이 하나로 구분한다."""
from alembic import op
from sqlalchemy import text

revision = "010"
down_revision = "009"


# 기존 답변은 대화방의 모델로 채우고 이름이 겹치는 이전 로컬 대화방은 이름만 구분한다.
def upgrade():
    op.execute("ALTER TABLE messages ADD COLUMN model_id INTEGER REFERENCES models(id)")
    op.execute("""UPDATE messages SET model_id=(SELECT model_id FROM sessions WHERE id=messages.session_id)
                  WHERE role='assistant'""")
    db = op.get_bind()
    rooms = db.execute(text("""SELECT s.id, s.title, coalesce(s.project_id,0) AS project, m.name
        FROM sessions s JOIN models m ON m.id=s.model_id JOIN providers p ON p.id=m.provider_id
        WHERE p.code='ollama' ORDER BY (SELECT max(id) FROM messages WHERE session_id=s.id) DESC, s.id DESC
        """)).all()
    used = {(room.project, room.title) for room in rooms}
    kept = set()
    for room in rooms:
        key = room.project, room.title
        if key not in kept:
            kept.add(key)
            continue
        number, title = 1, None
        while title is None or (room.project, title) in used:
            tail = f" ({room.name})" if number == 1 else f" ({room.name} {number})"
            title = room.title[:max(1, 128 - len(tail))] + tail
            number += 1
        used.add((room.project, title))
        db.execute(text("UPDATE sessions SET title=:title WHERE id=:id"), dict(title=title, id=room.id))


# 답변별 모델 기록의 유실을 방지하기 위해 백업 복원만 허용한다.
def downgrade():
    raise RuntimeError("이전 버전의 백업본을 사용하세요.")
