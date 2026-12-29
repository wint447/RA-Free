import re


# 긴 대화에서 결정, 요구, 오류, 후속 작업이 포함된 문장을 우선 발췌한다.
def extract(value):
    sentences = re.split(r"\n|(?<=[.!?])\s+", value.strip())
    for label, pattern in [("할 일", r"해야|예정|TODO|남은"), ("문제", r"실패|오류|error"),
                           ("결정", r"결정|선택|완료|적용|사용하기"), ("요청", r"해줘|해주세요")]:
        for sentence in sentences:
            if re.search(pattern, sentence, re.I):
                return f"[{label}] {sentence[:80]}"
    return sentences[0][:80]


# 이전 요약에 새로 밀려난 대화만 누적하고 최근 여덟 항목까지 유지한다.
def compress(previous, rows):
    lines = previous.splitlines()
    for row in rows:
        lines.append(f"{extract(row['prompt'])} → {extract(row['answer'])}")
    return "\n".join(lines[-8:])
