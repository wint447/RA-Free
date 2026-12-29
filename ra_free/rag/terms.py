"""한글과 소스 코드 이름을 같은 규칙으로 색인어와 검색어로 바꾼다."""
import re

WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[가-힣]+|[^\W\d_a-zA-Z가-힣]+")
PART = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
# 단어 뒤에 붙은 조사와 자주 쓰는 어미를 제거해 원래 낱말로 찾는다.
SUFFIX = re.compile(r"(?:에서는|으로는|이라는|에서|에게|으로|까지|부터|처럼|하는지|되는지|하는|되는|하고|하면|해서|"
                    r"했을|했던|합니까|됩니까|합니다|됩니다|하나요|되나요|했어|됐어|해요|돼요|하지|되지|하기|되기|하다|되다|되면|"
                    r"돼|해|한|할|된|될|인지|이란|이나|은|는|이|가|을|를|의|에|로|와|과|도|만|란)$")
STOP = set("""어디 어디서 어디에 무엇 무슨 뭐야 뭐지 어떤 어떻게 언제 누가 왜 설명 설명해 설명해줘 알려 알려줘 알려주세요
    해줘 해주세요 보여 보여줘 찾아 찾아줘 정리 정리해줘 요약 요약해줘 있는 있는지 있어 있나 있나요 있지 있니 하는지 되는지
    하나 하나요 되나 되나요 인가요 이거 그거 저거 이것 그것 그럼 그리고 그런데 대해 대한 관련 관련된 파일 코드 함수 클래스 프로젝트
    내용 부분 역할 방법 기능 현재 지금 여기 한글 한국어 예제 이유 경우 때 것 수 동안 며칠 얼마 얼마나 자세히 간단히 다시 좀더 문장 문장으로 답해 답해줘 말해 말해줘 만들 오늘 어때 있으면 없으면 되어 처리
    the an is are was what how where when why who which do does did in on of to for and or with this that it
    me my can you please show tell explain about file code function class project find""".split())


# 한글 낱말을 조사 차이에 덜 민감한 두 글자 조각으로 나눈다.
def pairs(word):
    return [word[i:i+2] for i in range(len(word) - 1)]


# 본문의 단어, 코드 이름의 구성 단어, 한글 조각을 색인어로 만든다.
def index_terms(text):
    result = []
    for word in WORD.findall(text):
        result.append(word.lower())
        if "가" <= word[0] <= "힣":
            if len(word) > 2:
                result.extend(pairs(word))
        else:
            parts = PART.findall(word)
            if len(parts) > 1:
                result.extend(p.lower() for p in parts if len(p) > 1)
    return " ".join(result)


# 질문에서 의미 있는 낱말만 골라 원형과 코드 이름의 구성 단어를 반환한다.
def query_words(text):
    words = {}
    for word in WORD.findall(text):
        low = word.lower()
        if len(low) < 2 or low in STOP:
            continue
        if "가" <= word[0] <= "힣":
            stem = SUFFIX.sub("", word)
            stem = stem if len(stem) >= 2 else word
            if stem not in STOP:
                words[stem] = [stem]
        else:
            parts = [p.lower() for p in PART.findall(word) if len(p) > 2]
            words[low] = [low] + (parts if len(parts) > 1 else [])
    return dict(list(words.items())[:32])
