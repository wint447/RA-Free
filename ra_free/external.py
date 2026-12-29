"""외부 AI에 보낼 내용을 전송 전에 보여주고 승인한 내용과 같은지 확인한다."""
from hashlib import sha256
import json
from time import time

from .core.token_manager import Budget
from .engine import max_cost, prepare
from .pricing import preview_budget, rate
from .providers import PROVIDERS, settings

LABEL = " (외부)"
# 확인한 뒤 이 시간(초)이 지나면 다시 확인받는다.
VALID = 600
NOTICE = {"gemini": "무료 등급 키로 보낸 내용은 Google이 제품 개선에 사용할 수 있습니다. 비밀번호나 회사 자료는 보내지 마세요."}


# API 키와 모델이 모두 설정된 외부 제공자만 반환하며 키는 포함하지 않는다.
def choices():
    rows = []
    for provider in PROVIDERS:
        if provider != "ollama":
            try:
                rows.append(dict(provider=provider, model=settings(provider)[0]))
            except ValueError:
                pass
    return rows


# 제공자 이름이나 전체 모델 이름이 정확히 일치할 때만 외부 모델로 해석한다.
def match(text):
    name = text.strip().removesuffix(LABEL.strip()).strip().lower()
    return next((row for row in choices() if name in (row["provider"], row["model"].lower())), None)


# 승인이 없거나 만료됐거나 확인한 내용과 다를 때 전송을 막는다.
class ApprovalError(ValueError):
    code = "APPROVAL"


# 모델, 대화방, 전송할 메시지, 출력 한도, 만료 시각(밀리초)이 하나라도 바뀌면 다른 값이 된다.
def digest(scope, context, project_id, expires):
    data = json.dumps([*scope, project_id, context.messages, context.budget.output, expires], ensure_ascii=False)
    return f"{expires}.{sha256(data.encode()).hexdigest()}"


# 엔진이 전송 직전에 호출할 검사를 만든다. 확인한 내용 그대로이고 유효기간 안일 때만 통과한다.
def verify(approval, project_id=None):
    # 만료 시각과 실제 전송 내용을 승인값과 비교한다.
    def check(scope, context):
        expires = approval.partition(".")[0] if isinstance(approval, str) else ""
        if not (expires.isascii() and expires.isdigit()) or approval != digest(scope, context, project_id, int(expires)):
            raise ApprovalError("확인한 뒤 전송 내용이 바뀌었습니다. 다시 확인해 주세요.")
        if not 0 < int(expires) - time() * 1000 <= VALID * 1000:
            raise ApprovalError("확인한 지 오래되어 전송하지 않았습니다. 다시 확인해 주세요.")
    return check


# 네트워크를 사용하지 않고 실제 전송 내용과 예상 최대 비용을 만든다.
def preview(path, provider, session, prompt, project_id=None, task=None):
    scope, context = prepare(provider, session, prompt, path, project_id, task)
    names = dict(system="지침", user="이전 질문", assistant="이전 답변")
    last = len(context.messages) - 1
    text = "\n\n".join(f"[{'이번 질문' if i == last else names[m['role']]}]\n{m['content']}"
                       for i, m in enumerate(context.messages))
    tokens = Budget(local=True).estimate(context.messages)
    amount = max_cost(scope, context)
    return dict(provider=provider, model=scope[1], content=text, history=context.stats["history_pairs"],
                input_tokens=tokens, output_limit=context.budget.output,
                max_cost=amount, budget=preview_budget(path, amount),
                rate=rate(provider, scope[1]), notice=NOTICE.get(provider, ""), valid_seconds=VALID,
                approval=digest(scope, context, project_id, int((time() + VALID) * 1000)))
