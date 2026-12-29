"""도구의 입력과 출력을 검사하는 최소한의 JSON 스키마 해석기."""

# bool은 int의 하위 형식이므로 숫자 검사에서 따로 제외한다.
TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


# 스키마와 다른 값은 위치를 알 수 있는 짧은 오류로 거절한다. 값 자체는 오류에 넣지 않는다.
def validate(schema, value, name="인자"):
    kind = schema["type"]
    if not isinstance(value, TYPES[kind]) or (isinstance(value, bool) and kind != "boolean"):
        raise ValueError(f"{name}의 형식은 {kind}이어야 합니다.")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{name}에 허용되지 않은 값이 있습니다.")
    if kind == "string" and not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10000):
        raise ValueError(f"{name}의 길이가 허용 범위를 벗어났습니다.")
    if kind in ("integer", "number") and not schema.get("minimum", value) <= value <= schema.get("maximum", value):
        raise ValueError(f"{name}의 값이 허용 범위를 벗어났습니다.")
    if kind == "array":
        if len(value) > schema.get("maxItems", 1000):
            raise ValueError(f"{name}의 항목이 너무 많습니다.")
        for item in value:
            validate(schema["items"], item, name)
    if kind == "object":
        fields = schema.get("properties", {})
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            raise ValueError("필수 인자가 없습니다: " + ", ".join(missing))
        # 모델이 만든 이름은 그대로 돌려주지 않고 개수만 알린다.
        extra = [key for key in value if key not in fields]
        if extra:
            raise ValueError(f"정의되지 않은 인자가 {len(extra)}개 있습니다.")
        for key, item in value.items():
            validate(fields[key], item, key)
