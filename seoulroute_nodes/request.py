"""노드 입력을 접수 본문으로 바꾸고, 보내기 전에 모델 조건을 검사합니다.

상류에 보내 놓고 거절당하면 과금 여부가 불명확해지므로, 알 수 있는 조건은 접수 전에 막습니다.
"""

from __future__ import annotations

from typing import Any

from .errors import SeoulRouteError

# 기본 목록은 공개 API의 input+parameters 형식으로 지금 접수할 수 있는 모델입니다.
# r2v는 공개 API에서 닫혀 있어 열린 뒤 config.json의 models로 더합니다. 판매 범위는 가격표 확정 뒤 다시 맞춥니다.
BUILTIN_MODELS = ("happyhorse-1.1-t2v", "happyhorse-1.1-i2v", "wan3.0-video")
RESOLUTIONS = ("480P", "720P", "1080P")
RATIOS = ("auto", "16:9", "9:16", "1:1", "4:3", "3:4", "4:5", "5:4", "21:9", "9:21")
MAX_PROMPT = 8000


def model_list(extra: tuple[str, ...] = ()) -> list[str]:
    seen: list[str] = []
    for m in (*BUILTIN_MODELS, *extra):
        if m not in seen:
            seen.append(m)
    return seen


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
    lo, hi = rng.get("min"), rng.get("max")
    if isinstance(lo, int) and isinstance(hi, int) and not lo <= duration <= hi:
        raise SeoulRouteError("invalid_media_input", detail=f"duration: {lo}~{hi}")
    resolutions = capability.get("resolutions")
    if isinstance(resolutions, list) and resolutions and resolution not in resolutions:
        raise SeoulRouteError("invalid_media_input", detail=f"resolution: {', '.join(map(str, resolutions))}")
    ratios = capability.get("ratios")
    if ratio and isinstance(ratios, list) and ratios and ratio not in ratios:
        raise SeoulRouteError("invalid_media_input", detail=f"ratio: {', '.join(map(str, ratios))}")

    rule = capability.get("image_input")
    if not isinstance(rule, dict):
        if images:
            raise SeoulRouteError("model_mismatch")
        return
    mode = rule.get("mode")
    allowed = {
        "text": {"text"},
        "first_frame": {"first_frame"},
        "reference_images": {"reference_images"},
        "frames_or_references": {"first_frame", "reference_images"},
    }.get(mode, {kind})
    if kind not in allowed and not (kind == "text" and rule.get("min", 0) == 0):
        raise SeoulRouteError("model_mismatch")
    lo, hi = rule.get("min"), rule.get("max")
    if isinstance(hi, int) and images > hi:
        raise SeoulRouteError("too_many_images", detail=f"max: {hi}")
    if isinstance(lo, int) and images < lo:
        raise SeoulRouteError("model_mismatch")
    max_bytes = rule.get("max_bytes")
    if isinstance(max_bytes, int) and any(b > max_bytes for b in image_bytes):
        raise SeoulRouteError("image_too_large")


def build_body(model: str, prompt: str, *, duration: int, resolution: str, ratio: str | None,
               seed: int | None, first_frame: str | None, references: list[str]) -> dict[str, Any]:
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
    return {"model": model, "prompt": prompt, "metadata": {"input": inp, "parameters": params}}
