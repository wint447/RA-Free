from ..models import Usage


# 답변과 연결된 사용 기록을 같은 트랜잭션에 추가한다.
def record(db, reply, duration_ms, input_tokens=None, output_tokens=None):
    db.add(Usage(message=reply, duration_ms=duration_ms,
                 input_tokens=input_tokens, output_tokens=output_tokens))
