import re
from heapq import nlargest
from .database.repositories import memories


# 영문 대소문자와 한글 조사 차이에 덜 민감하도록 단어와 두 글자 조각을 추출한다.
def terms(value):
    words = re.findall(r"\w{2,}", value.casefold())
    return set(words) | {w[i:i+2] for w in words for i in range(len(w)-1)}


# 질문과의 일치도, 중요도, 범위, 등록순으로 최대 다섯 건을 고른다.
def recall(db, scope, project_id, prompt):
    sid = memories.room_id(db, scope, project_id)
    keywords = terms(prompt)

    # 짧은 사용자 선호도도 중요도에 따라 후보에 포함한다.
    def score(row):
        matches = len(keywords & terms(row.content))
        return (min(matches, 10) * 2 + row.importance,
                {"user": 0, "project": 1, "session": 2}[row.scope], row.id)

    rows = nlargest(5, memories.applicable(db, sid, project_id), key=score)
    return list(dict.fromkeys(row.content for row in rows))


