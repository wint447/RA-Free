"""질문 종류에 맞는 설치 모델을 추천한다. 모델을 바꾸거나 외부 제공자를 권하지 않는다."""
import re

# 16GB 메모리에서 다른 프로그램과 함께 쓰기 어려운 크기는 추천하지 않는다.
MAX_SIZE = 10 * 10**9
# 이보다 작은 모델은 한국어 답변 품질이 낮아 빠르더라도 추천하지 않는다.
MIN_PARAMETERS = 10**9
# 크기 차이가 작으면 모델을 바꾸는 시간만 늘어나므로 추천하지 않는다.
GAP = 1.5

CODER = re.compile(r"coder|code|starcoder|devstral", re.I)
CODE = re.compile(
    r"```|\b(?:def|class|return|import|SELECT|public|void)\b.*[(:;{]|"
    r"코드|함수|메서드|클래스|리팩터|리팩토|디버그|디버깅|컴파일|버그|스크립트|정규식|단위 테스트|"
    r"\b(?:python|java|javascript|typescript|c#|sql|html|css|api|bug|debug|refactor|function|regex)\b", re.I)
LIGHT = re.compile(r"번역|맞춤법|오타|한 줄|한 문장|한 단어|짧게|간단히|\b(?:translate|typo|briefly)\b", re.I)
DEEP = re.compile(r"분석|비교|설계|전략|장단점|근거를|단계별|검토|\b(?:analy[sz]e|compare|design|trade-?offs?)\b", re.I)
REASON = dict(code="코드 질문에는 코드용 모델이 더 맞을 수 있습니다.",
              deep="분석이 필요한 질문에는 더 큰 모델이 나을 수 있습니다. 대신 느려질 수 있습니다.",
              light="간단한 질문은 더 작은 모델로 빠르게 답할 수 있습니다.")


# 특징이 뚜렷한 질문만 종류를 정하고 애매하면 None을 반환한다.
def classify(question):
    if CODE.search(question):
        return "code"
    if DEEP.search(question) or len(question) > 1500:
        return "deep"
    return "light" if LIGHT.search(question) else None


# 모델 이름에 코드용 표시가 있는지 확인한다.
def is_coder(name):
    return bool(CODER.search(name))


# 4.0B, 595.78M 같은 표기를 비교할 수 있는 숫자로 바꾸고 모르면 0을 반환한다.
def parameters(row):
    match = re.fullmatch(r"([\d.]+)\s*([KMBT])", str(row.get("parameters") or "").strip(), re.I)
    return float(match[1]) * dict(K=1e3, M=1e6, B=1e9, T=1e12)[match[2].upper()] if match else 0


# 현재 모델보다 뚜렷하게 알맞은 설치 모델이 있을 때만 이름과 이유를 반환한다.
def recommend(rows, selected, question):
    task = classify(question)
    current = next((row for row in rows if row["name"] == selected), None)
    if not task or not current:
        return None
    others = [row for row in rows if row["selectable"] and row is not current
              and (row["size"] or 0) <= MAX_SIZE and parameters(row) >= MIN_PARAMETERS]
    size = parameters(current)
    if task == "code":
        found = [] if is_coder(selected) else [row for row in others if is_coder(row["name"])]
        best = max(found, key=parameters, default=None)
    else:
        general = [row for row in others if not is_coder(row["name"])]
        if task == "deep":
            best = max((r for r in general if size and parameters(r) >= size * GAP), key=parameters, default=None)
        else:
            best = min((r for r in general if parameters(r) * GAP <= size), key=parameters, default=None)
    return dict(model=best["name"], task=task, reason=REASON[task]) if best else None
