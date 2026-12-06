"""ComfyUI IMAGE 텐서를 서버가 받는 data URI(PNG)로 바꿉니다."""

from __future__ import annotations

import base64
import io

import numpy as np
from PIL import Image

from .errors import SeoulRouteError

# 서버 쪽 상한과 별개로, 너무 큰 원본은 긴 변을 먼저 이 크기로 줄입니다.
MAX_SIDE = 4096


def tensor_to_pils(images) -> list[Image.Image]:
    """[B,H,W,C] 0~1 실수 텐서를 PIL 이미지 목록으로 바꿉니다."""
    if images is None:
        return []
    array = images.detach().cpu().numpy() if hasattr(images, "detach") else np.asarray(images)
    if array.ndim == 3:
        array = array[None, ...]
    out = []
    for frame in array:
        data = np.clip(frame * 255.0, 0, 255).astype(np.uint8)
        if data.shape[-1] == 1:
            data = data[..., 0]
        out.append(Image.fromarray(data).convert("RGB"))
    return out


def encode_png(image: Image.Image, max_bytes: int) -> bytes:
    img = image
    if max(img.size) > MAX_SIDE:
        img = img.copy()
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    for _ in range(12):
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            return data
        w, h = img.size
        if min(w, h) < 256:
            break
        img = img.resize((int(w * 0.8), int(h * 0.8)), Image.LANCZOS)
    raise SeoulRouteError("image_too_large")


def to_data_uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
