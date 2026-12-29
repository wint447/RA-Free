from dataclasses import dataclass
from math import ceil
import re

# 공백 하나는 다음 단어의 토큰에 포함되고, 줄바꿈과 들여쓰기는 별도 토큰으로 센다.
PIECES = re.compile(r"([A-Za-z]+)|( (?=[^\s\d]))|(\s+)|([\U00010000-\U0010ffff])|(.)", re.S)


# 필수 지침과 질문만으로 입력 한도를 초과한 요청을 구분한다.
class ContextOverflow(ValueError):
    pass


# Qwen3 실측값을 바탕으로 문자 종류별 토큰 수를 실제보다 약간 크게 추정한다.
def count_tokens(text):
    total = 0
    for word, space, blank, wide, _ in PIECES.findall(text):
        if word:
            total += (len(word) + 5) // 6
        elif wide:
            total += 2
        elif blank:
            total += 1 + ("\n" in blank and blank[-1] != "\n") + len(blank) // 32
        elif not space:
            total += 1
    return total


# 외부 모델은 생각 토큰도 출력에 포함하므로 답변이 잘리지 않게 여유를 두되 비용 상한을 정한다.
EXTERNAL_LIMITS = 16384, 4096


# 모델별 출력 공간과 대화 템플릿 여유를 먼저 확보한다.
@dataclass(frozen=True)
class Budget:
    context: int = 4096
    output: int = 1024
    local: bool = False
    scale: float = 1.0

    # 로컬 모델은 실제 토큰 수로 구한 보정값을 곱하고, 토크나이저를 측정하지 않은 외부 모델은 기존처럼 바이트 수로 넉넉하게 계산한다.
    def count(self, text):
        return ceil(count_tokens(text) * self.scale) if self.local else len(text.encode("utf8"))

    # 메시지별 구분자와 템플릿 여유를 더해 전체 입력량을 추정한다.
    def estimate(self, messages):
        return 64 + sum(12 + self.count(m["content"]) for m in messages)

    # 출력 예약분까지 고려해 전체 요청이 들어가는지 판정한다.
    def fits(self, messages):
        return self.estimate(messages) + self.output <= self.context
