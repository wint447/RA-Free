"""PC와 파일에 영향을 주지 않는 기본 도구."""
import ast
from datetime import datetime, timedelta
from decimal import Context, Decimal
from fractions import Fraction
import math
import operator
import re

from .files import FILE_TOOLS
from .commands import PRESETS, suggest
from .registry import Registry, Tool

BITS = 4096
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
             ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
FUNCTIONS = {"abs": (abs, 1, 1), "min": (min, 1, 20), "max": (max, 1, 20)}


# 지나치게 큰 수로 PC를 멈추지 못하게 크기를 제한한다.
def bounded(value):
    value = Fraction(value)
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > BITS:
        raise ValueError("계산할 수 있는 크기를 넘었습니다.")
    return value


# 결과 크기를 먼저 추정한 뒤 거듭제곱을 계산한다.
def power(base, exponent):
    if exponent.denominator != 1:
        return bounded(Fraction(str(float(base) ** float(exponent)))) if base >= 0 else fail()
    size = max(base.numerator.bit_length(), base.denominator.bit_length())
    if abs(exponent) * size > BITS:
        raise ValueError("계산할 수 있는 크기를 넘었습니다.")
    return bounded(base ** int(exponent))


# 지원하지 않는 식을 같은 문구로 거절한다.
def fail():
    raise ValueError("숫자와 + - * / // % **, 괄호, sqrt, abs, round, min, max만 계산할 수 있습니다.")


# 허용한 구문만 직접 계산하며 파이썬 코드로 실행하지 않는다.
def evaluate(node):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return bounded(Fraction(str(node.value)))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = evaluate(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp):
        left, right = evaluate(node.left), evaluate(node.right)
        if isinstance(node.op, ast.Pow):
            return power(left, right)
        if type(node.op) in OPERATORS:
            return bounded(OPERATORS[type(node.op)](left, right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        name, args = node.func.id, [evaluate(item) for item in node.args]
        if name == "sqrt" and len(args) == 1 and args[0] >= 0:
            root = Fraction(math.isqrt(args[0].numerator), math.isqrt(args[0].denominator))
            return root if root * root == args[0] else bounded(Fraction(str(math.sqrt(args[0]))))
        if name == "round" and (len(args) == 1 or len(args) == 2 and args[1].denominator == 1 and abs(args[1]) <= 100):
            # 사람이 기대하는 반올림(0.5는 올림)을 쓴다.
            scale = Fraction(10) ** int(args[1] if len(args) == 2 else 0)
            return Fraction(math.floor(abs(args[0]) * scale + Fraction(1, 2)) * (1 if args[0] >= 0 else -1)) / scale
        if name in FUNCTIONS and FUNCTIONS[name][1] <= len(args) <= FUNCTIONS[name][2]:
            return bounded(FUNCTIONS[name][0](*args))
    return fail()


# 식을 정확한 분수로 계산하고 나누어떨어지지 않으면 유효숫자 15자리로 표시한다.
def calculate(args, context):
    text = args["expression"].replace("×", "*").replace("÷", "/").replace("−", "-").replace("^", "**").rstrip("= ")
    # 함수 인자의 쉼표와 구분하기 위해 글자가 없는 식에서만 천 단위 쉼표를 지운다.
    if not re.search(r"[A-Za-z]", text):
        text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    try:
        value = evaluate(ast.parse(text.strip(), mode="eval").body)
    except ZeroDivisionError:
        raise ValueError("0으로 나눌 수 없습니다.") from None
    except (SyntaxError, OverflowError, RecursionError, MemoryError):
        fail()
    if value.denominator == 1:
        result, exact = str(value.numerator), True
    else:
        number = Context(prec=15).divide(Decimal(value.numerator), Decimal(value.denominator))
        result, exact = format(number, "f") if -15 < number.adjusted() < 30 else str(number), Fraction(number) == value
    return dict(result=result.rstrip("0").rstrip(".") if "." in result and "E" not in result else result, exact=exact)


# PC 시계로 오늘 또는 지정한 일수만큼 떨어진 날짜와 요일을 확인한다.
def current_time(args, context):
    now = datetime.now().astimezone() + timedelta(days=args.get("days", 0))
    return dict(date=now.strftime("%Y-%m-%d"), weekday="월화수목금토일"[now.weekday()] + "요일",
                time=now.strftime("%H:%M"), utc_offset=now.strftime("%z"))


TOOLS = Registry(
    Tool("calculate", "계산", "숫자 계산을 정확하게 한다. 곱셈, 나눗셈, 큰 수, 비율 계산에는 반드시 사용한다.",
         dict(type="object", required=["expression"], properties=dict(
             expression=dict(type="string", description="숫자와 연산자만 쓴 식. 예: (1250*12)/3", minLength=1, maxLength=200))),
         dict(type="object", required=["result", "exact"],
              properties=dict(result=dict(type="string"), exact=dict(type="boolean"))),
         calculate, lambda args, result: f"{args['expression']} = {result['result']}"),
    Tool("current_time", "날짜·시각", "오늘 날짜, 요일, 현재 시각을 확인한다. 며칠 전이나 후의 날짜도 구한다.",
         dict(type="object", properties=dict(
             days=dict(type="integer", description="오늘에서 더할 일수. 어제는 -1, 생략하면 오늘", minimum=-36500, maximum=36500))),
         dict(type="object", required=["date", "weekday", "time", "utc_offset"], properties={
             key: dict(type="string") for key in ("date", "weekday", "time", "utc_offset")}),
         current_time, lambda args, result: f"{result['date']} {result['weekday']} {result['time']}"),
    *FILE_TOOLS,
    Tool("suggest_check", "검증 명령 제안", "Python 검증 또는 RA-Free Windows 앱 빌드(desktop)를 제안한다. 실행은 사용자가 /run 명령으로 승인한다.",
         dict(type="object", required=["kind"], properties=dict(kind=dict(type="string", enum=list(PRESETS)))),
         dict(type="object", required=["command", "status"], properties=dict(
             command=dict(type="string"), status=dict(type="string"))),
         suggest, lambda args, result: result["command"] + " · " + result["status"], "read"),
)
