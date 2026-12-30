"""외부 모델의 공개 요금으로 비용을 추정한다. 실제 청구액은 제공자 화면에서 확인해야 한다."""
from datetime import date, timezone
import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from .database import db_engine, repository
from .database.models import GenerationRun
from .database.repositories import settings as store
from .database.repositories.runs import recover

# 공식 요금표를 확인한 날짜. 요금이 바뀌면 아래 표와 함께 고친다.
CHECKED = "2026-12-29"
# 적용 시작일, 100만 토큰당 입력과 출력(생각 토큰 포함) 달러 요금을 최신순으로 적는다.
PRICES = {("gemini", "gemini-3.8-flash"): [(date(2027, 1, 1), 1.50, 7.50), (date.min, 0.75, 3.75)]}

# 서버가 답변을 만들기 전에 거절해 비용이 없는 오류
REJECTED = ("MODEL_BUSY", "MODEL_AUTH", "MODEL_RATE_LIMIT", "MODEL_QUOTA", "MODEL_NOT_FOUND")
BUDGET = "external_budget_usd"


# 월 예산을 지킬 수 없는 외부 전송을 막는다.
class BudgetError(ValueError):
    code = "BUDGET"


# 해당 날짜의 요금을 찾고 확인하지 않은 모델은 None을 반환한다.
def rate(provider, model, day=None):
    day = day or date.today()
    return next(((into, out) for start, into, out in PRICES.get((provider, model), []) if day >= start), None)


# 토큰 수나 요금을 모르면 0으로 속이지 않고 None을 반환한다.
def cost(provider, model, inputs, outputs, day=None):
    price = rate(provider, model, day)
    if price is None or inputs is None or outputs is None:
        return None
    return (inputs * price[0] + outputs * price[1]) / 1e6


# DB에 저장된 세계 표준시를 사용자 PC의 날짜로 바꾼다.
def local_day(created):
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return created.astimezone().date()


# 요청 하나를 비용 확정, 진행 중, 서버 거절, 비용 미확인으로 나누고 예산에 잡을 금액을 정한다.
def charge(run):
    if run.status in ("PENDING", "GENERATING"):
        return "pending", run.reserved_cost or 0
    value = cost(run.provider, run.model, run.input_tokens, run.output_tokens, local_day(run.created_at))
    if value is not None:
        return "known", value
    if run.status == "FAILED" and run.error_code in REJECTED:
        return "rejected", 0
    # 실제 사용량을 모르면 예산에는 전송 전에 예약한 최대 비용을 그대로 잡아 둔다.
    return "unknown", run.reserved_cost or 0


# 외부 요청을 요청 번호당 한 번씩만 날짜와 함께 읽는다.
def external_runs(db):
    columns = [GenerationRun.provider, GenerationRun.model, GenerationRun.status, GenerationRun.error_code,
               GenerationRun.input_tokens, GenerationRun.output_tokens, GenerationRun.reserved_cost,
               GenerationRun.created_at]
    for run in db.execute(select(*columns).where(GenerationRun.provider != "ollama")):
        yield run, local_day(run.created_at)


# 설정한 월 예산을 달러로 반환하고 없으면 None을 반환한다.
def budget(db):
    value = store.get(db, BUDGET)
    return float(value) if value else None


# 월 예산을 저장하거나 None으로 해제한다.
def set_budget(path, limit):
    if limit is not None and (type(limit) not in (int, float) or not math.isfinite(limit) or not 0.01 <= limit <= 10000):
        raise ValueError("예산은 0.01~10000달러로 입력하세요. 예: /budget 5")
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db, db.begin():
        if limit is None:
            store.remove(db, BUDGET)
        else:
            store.put(db, BUDGET, str(limit))


# 이번 달에 예산에서 이미 잡힌 금액을 합산한다. 진행 중이거나 비용을 모르는 요청도 포함한다.
def committed(db, today=None):
    today = today or date.today()
    return sum(charge(run)[1] for run, day in external_runs(db) if (day.year, day.month) == (today.year, today.month))


# 이번 요청의 최대 비용까지 더해도 예산 안인지 확인하고 예산 현황을 반환한다.
def ensure_budget(db, amount):
    limit = budget(db)
    if limit is None:
        return None
    if amount is None:
        raise BudgetError("요금을 모르는 모델이라 월 예산을 지킬 수 없어 보내지 않았습니다. /budget off로 해제할 수 있습니다.")
    spent = committed(db)
    if spent + amount > limit + 1e-9:
        raise BudgetError(f"월 예산 ${limit:.2f}을 넘을 수 있어 보내지 않았습니다. "
                          f"사용·예약 ${spent:.4f}, 이번 요청 최대 ${amount:.4f}. /budget으로 바꿀 수 있습니다.")
    return dict(limit=limit, committed=spent)


# 미리보기에서 전송 전에 예산을 확인한다.
def preview_budget(path, amount):
    repository.ensure_ready(path)
    with Session(db_engine(path)) as db:
        return ensure_budget(db, amount)


# 요청 기록과 같은 잠금 안에서 예산을 확인해 동시에 보낸 요청이 함께 예산을 넘지 못하게 한다.
def reservation(amount):
    # 종료된 창이 남긴 예약을 먼저 정리한다.
    def check(db):
        recover(db)
        ensure_budget(db, amount)
    return dict(reserved=amount, check=check)


# 외부 요청의 오늘, 이번 달, 전체 비용과 모델별·날짜별 사용량, 예산 현황을 합산한다.
def summary(path, today=None):
    today = today or date.today()
    repository.ensure_ready(path)
    result = dict(today_requests=0, today_cost=0.0, month_requests=0, month_cost=0.0, requests=0, cost=0.0,
                  unknown=0, rejected=0, pending=0, month_unknown=0, checked_on=CHECKED)
    by_model, by_day = {}, {}
    with Session(db_engine(path)) as db:
        for run, day in external_runs(db):
            kind, value = charge(run)
            value = value if kind == "known" else 0.0
            this_month = (day.year, day.month) == (today.year, today.month)
            row = by_model.setdefault((run.provider, run.model), dict(
                provider=run.provider, model=run.model, today_requests=0, today_cost=0.0, month_requests=0,
                month_cost=0.0, month_input=0, month_output=0, requests=0, cost=0.0, unknown=0))
            for total in (result, row):
                total["requests"] += 1
                total["cost"] += value
                total["unknown"] += kind == "unknown"
                if this_month:
                    total["month_requests"] += 1
                    total["month_cost"] += value
                if day == today:
                    total["today_requests"] += 1
                    total["today_cost"] += value
            result["rejected"] += kind == "rejected"
            result["pending"] += kind == "pending"
            if this_month:
                result["month_unknown"] += kind == "unknown"
                row["month_input"] += run.input_tokens or 0
                row["month_output"] += run.output_tokens or 0
                daily = by_day.setdefault(day.isoformat(), dict(date=day.isoformat(), requests=0, cost=0.0))
                daily["requests"] += 1
                daily["cost"] += value
        limit = budget(db)
        result.update(budget=limit, committed=committed(db, today))
    result["remaining"] = None if limit is None else max(0.0, limit - result["committed"])
    result["models"] = sorted(by_model.values(), key=lambda row: (-row["month_requests"], row["provider"], row["model"]))
    result["days"] = [by_day[key] for key in sorted(by_day)]
    return result
