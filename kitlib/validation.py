"""JSON Schemaによる検証。エラーは日本語で、どこを直せばよいか分かる形で返す。"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError

from .paths import SCHEMA_DIR

SCHEMA_FILES = {
    "procedure": "procedure.schema.json",
    "stumble_point": "stumble_point.schema.json",
    "ojt_record_draft": "ojt_record_draft.schema.json",
    "ojt_record": "ojt_record.schema.json",
}

KIND_LABELS = {
    "procedure": "業務手順",
    "stumble_point": "つまずきポイント",
    "ojt_record_draft": "OJT記録（下書き）",
    "ojt_record": "OJT記録（確定）",
}


@lru_cache(maxsize=None)
def load_schema(kind: str) -> dict[str, Any]:
    path = SCHEMA_DIR / SCHEMA_FILES[kind]
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _validator(kind: str) -> Draft202012Validator:
    return Draft202012Validator(load_schema(kind), format_checker=FormatChecker())


def _location(error: ValidationError) -> str:
    parts = []
    for p in error.absolute_path:
        parts.append(f"[{p + 1}件目]" if isinstance(p, int) else str(p))
    return ".".join(parts).replace(".[", "[") or "(全体)"


def _message(error: ValidationError) -> str:
    v = error.validator
    value = error.validator_value
    inst = error.instance
    if v == "required":
        missing = [k for k in value if isinstance(inst, dict) and k not in inst]
        return f"必須項目がありません：{', '.join(missing)}"
    if v == "additionalProperties":
        allowed = set(error.schema.get("properties", {}))
        extra = [k for k in inst if k not in allowed] if isinstance(inst, dict) else []
        return f"定義にない項目があります：{', '.join(extra)}"
    if v == "const":
        return f"値は \"{value}\" にしてください"
    if v == "enum":
        return "次のいずれかにしてください：" + " / ".join(str(x) for x in value)
    if v == "pattern":
        return f"形式が違います（\"{inst}\"）。決められた形式：{value}"
    if v == "maxLength":
        return f"{value}文字以内にしてください（現在{len(inst)}文字）"
    if v == "minLength":
        return "空にできません"
    if v == "maxItems":
        return f"{value}件以内にしてください（現在{len(inst)}件）"
    if v == "minItems":
        return f"{value}件以上必要です"
    if v == "uniqueItems":
        return "同じ内容が重複しています"
    if v == "type":
        return f"型が違います（{value} にしてください）"
    if v in ("minimum", "maximum"):
        return f"範囲外の値です（{'最小' if v == 'minimum' else '最大'} {value}）"
    if v == "format" and value == "date":
        return f"日付はYYYY-MM-DD形式の実在する日付にしてください（\"{inst}\"）"
    return error.message


def validate_payload(payload: Any, kind: str | None = None) -> list[str]:
    """payloadを検証し、エラー文のリストを返す（空なら合格）。"""
    if not isinstance(payload, dict):
        return ["JSONは { } で囲んだオブジェクトにしてください"]
    kind = kind or payload.get("kind")
    if kind not in SCHEMA_FILES:
        return [
            "kind は procedure / stumble_point / ojt_record_draft / ojt_record "
            f"のいずれかにしてください（現在：{payload.get('kind')!r}）"
        ]
    errors = sorted(_validator(kind).iter_errors(payload), key=lambda e: list(e.absolute_path))
    return [f"{_location(e)}：{_message(e)}" for e in errors]
