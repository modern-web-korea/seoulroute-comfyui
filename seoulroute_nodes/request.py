"""노드 입력을 접수 본문으로 바꾸고, 보내기 전에 모델 조건을 검사합니다.

상류에 보내 놓고 거절당하면 과금 여부가 불명확해지므로, 알 수 있는 조건은 접수 전에 막습니다.
"""

from __future__ import annotations

from typing import Any

import re

from .errors import SeoulRouteError

_SAFE = re.compile(r"^[A-Za-z0-9_.:*x/-]{1,32}$")


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _strings(value: Any) -> list[str] | None:
    """서버 목록 가운데 안전한 문자열만 남깁니다. 목록이 아니면 None입니다."""
    if not isinstance(value, list):
        return None
    return [v for v in value if isinstance(v, str) and _SAFE.fullmatch(v)]

# 공개 가격표의 영상 조건입니다. 행사 및 별도 서버의 허용 목록은 달라질 수 있습니다.
PUBLIC_MODELS = ("happyhorse-1.1-t2v",)
PUBLIC_RESOLUTIONS = ("720P", "1080P")
OTHER_MODELS = ("happyhorse-1.1-i2v", "wan3.0-video")
RATIOS = ("auto", "16:9", "9:16", "1:1", "4:3", "3:4", "4:5", "5:4", "21:9", "9:21")
MAX_PROMPT = 8000


def video_menu(public: bool, extra: tuple[str, ...]) -> tuple[list[str], list[str]]:
    models = PUBLIC_MODELS if public else PUBLIC_MODELS + OTHER_MODELS
    resolutions = PUBLIC_RESOLUTIONS if public else ("480P", *PUBLIC_RESOLUTIONS)
    return list(dict.fromkeys((*models, *extra))), list(resolutions)


def check_public_selection(model: str, resolution: str, extra: tuple[str, ...]) -> None:
    models, resolutions = video_menu(True, extra)
    if model not in models or resolution not in resolutions:
        raise SeoulRouteError("video_not_listed")


def _expected_input(model: str) -> str | None:
    if model.endswith("-t2v"):
        return "text"
    if model.endswith("-i2v"):
        return "first_frame"
    if model.endswith("-r2v"):
        return "reference_images"
    return None


def validate(model: str, *, duration: int, resolution: str, ratio: str | None,
             first_frame: int, references: int, image_bytes: list[int],
             capability: dict | None) -> None:
    if first_frame and references:
        raise SeoulRouteError("image_conflicting")
    images = first_frame or references
    kind = "first_frame" if first_frame else "reference_images" if references else "text"

    if capability is None:
        expected = _expected_input(model)
        if expected is not None and expected != kind:
            raise SeoulRouteError("model_mismatch")
        if references > 9:
            raise SeoulRouteError("too_many_images")
        return

    if not isinstance(capability, dict):
        capability = {}
    rng = capability.get("duration")
    rng = rng if isinstance(rng, dict) else {}
    lo, hi = _int(rng.get("min")), _int(rng.get("max"))
    if lo is not None and hi is not None and not lo <= duration <= hi:
        raise SeoulRouteError("invalid_media_input", detail=f"duration: {lo}~{hi}")
    resolutions = _strings(capability.get("resolutions"))
    if resolutions and resolution not in resolutions:
        raise SeoulRouteError("invalid_media_input", detail=f"resolution: {', '.join(resolutions)}")
    ratios = _strings(capability.get("ratios"))
    if ratio and ratios and ratio not in ratios:
        raise SeoulRouteError("invalid_media_input", detail=f"ratio: {', '.join(ratios)}")

    rule = capability.get("image_input")
    if not isinstance(rule, dict):
        if images:
            raise SeoulRouteError("model_mismatch")
        return
    mode = rule.get("mode") if isinstance(rule.get("mode"), str) else None
    allowed = {
        "text": {"text"},
        "first_frame": {"first_frame"},
        "reference_images": {"reference_images"},
        "frames_or_references": {"first_frame", "reference_images"},
    }.get(mode, {kind})
    lo, hi = _int(rule.get("min")), _int(rule.get("max"))
    if kind not in allowed and not (kind == "text" and (lo or 0) == 0):
        raise SeoulRouteError("model_mismatch")
    if hi is not None and images > hi:
        raise SeoulRouteError("too_many_images", detail=f"max: {hi}")
    if lo is not None and images < lo:
        raise SeoulRouteError("model_mismatch")
    max_bytes = _int(rule.get("max_bytes"))
    if max_bytes is not None and max_bytes > 0 and any(b > max_bytes for b in image_bytes):
        raise SeoulRouteError("image_too_large")


def build_body(model: str, prompt: str, *, duration: int, resolution: str, ratio: str | None,
               seed: int | None, first_frame: str | None, references: list[str], watermark: bool = False) -> dict[str, Any]:
    """공개 명세의 input+parameters 모양(MediaVideoRequest)입니다. 최상위 prompt도 필수입니다."""
    prompt = prompt.strip()
    if not prompt:
        raise SeoulRouteError("prompt_required")
    if len(prompt) > MAX_PROMPT:
        raise SeoulRouteError("invalid_media_input", detail=f"prompt: <= {MAX_PROMPT}")
    media: list[dict[str, str]] = []
    if first_frame:
        media.append({"type": "first_frame", "url": first_frame})
    media.extend({"type": "reference_image", "url": uri} for uri in references)
    inp: dict[str, Any] = {"prompt": prompt}
    if media:
        inp["media"] = media
    params: dict[str, Any] = {"duration": int(duration), "resolution": resolution}
    if ratio:
        params["ratio"] = ratio
    if seed is not None:
        params["seed"] = int(seed)
    if watermark:
        params["watermark"] = True  # 끄면 보내지 않습니다. 그때는 기관 설정을 따릅니다
    return {"model": model, "prompt": prompt, "metadata": {"input": inp, "parameters": params}}
