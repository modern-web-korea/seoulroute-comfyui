"""계정 노드에 보일 문자열입니다. 서버 값은 계약 형식에 맞는 것만 씁니다."""

from __future__ import annotations

import re

from .config import MODEL_ID

_SAFE = re.compile(r"^[A-Za-z0-9_.:*x/-]{1,32}$")
_AMOUNT = re.compile(r"^-?[0-9]{1,15}(?:\.[0-9]{1,6})?$")
_TIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{5,15}(?:Z|[+-][0-9]{2}:?[0-9]{2})?$")


def _int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _safe_list(value) -> list[str]:
    return [v for v in value if isinstance(v, str) and _SAFE.fullmatch(v)] if isinstance(value, list) else []


def describe_model(m: dict) -> str:
    """서버가 준 모델 조건을 보여 줍니다. 계약 형식에 맞는 값만 씁니다."""
    model_id = m.get("id") if isinstance(m.get("id"), str) and MODEL_ID.fullmatch(m["id"]) else "?"
    dur = m.get("duration") if isinstance(m.get("duration"), dict) else {}
    res = "/".join(_safe_list(m.get("resolutions"))) or "-"
    ratios = "/".join(_safe_list(m.get("ratios"))) or "-"
    line = f"model {model_id}: {_int(dur.get('min'))}~{_int(dur.get('max'))}s, {res}, ratios {ratios}"
    rule = m.get("image_input")
    if isinstance(rule, dict):
        mode = rule.get("mode") if isinstance(rule.get("mode"), str) and _SAFE.fullmatch(rule["mode"]) else "?"
        mb = _int(rule.get("max_bytes"))
        size = f", <= {mb // (1024 * 1024)}MB" if mb else ""
        line += f", images {mode} {_int(rule.get('min'))}~{_int(rule.get('max'))}{size}"
    else:
        line += ", text only"
    return line


def describe_usage(usage: dict) -> list[str]:
    lines = []
    for k in ("limit", "usage_remaining", "usage_pending"):
        v = usage.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) or isinstance(v, str) and _AMOUNT.fullmatch(v):
            lines.append(f"{k}: {v}")
    v = usage.get("usage_updated_at")
    if isinstance(v, str) and _TIME.fullmatch(v):
        lines.append(f"usage_updated_at: {v}")
    return lines
