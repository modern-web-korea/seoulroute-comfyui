"""키·주소 설정을 읽고 키 종류를 판별합니다.

키는 노드 위젯으로 받지 않습니다. 위젯 값은 워크플로우 JSON과 PNG 메타데이터에 저장되어
이미지나 워크플로우를 공유할 때 함께 퍼지기 때문입니다.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .errors import SeoulRouteError

ENV_API_KEY = "SEOULROUTE_API_KEY"
ENV_API_URL = "SEOULROUTE_API_URL"
ENV_CONFIG_DIR = "SEOULROUTE_CONFIG_DIR"

# 행사 키는 접두사 없는 32바이트 base64url(43자)이고, 일반 API 키는 sr_(옛 kh_) + 공개 ID 16자 + _ + 비밀 43자입니다.
# SeoulRoute MCP의 판별(packages/mcp/src/config.ts)과 같게 둡니다.
EVENT_KEY = re.compile(r"^[A-Za-z0-9_-]{43}$")
GENERAL_KEY = re.compile(r"^(?:sr|kh)_[a-z0-9]{16}_[A-Za-z0-9_-]{43}$")

DEFAULT_EVENT_GATEWAY = "https://gateway.seoulroute.ai"
PUBLIC_API_ORIGIN = "https://api.seoulroute.ai"
DEFAULT_MAX_IMAGE_MB = 10
SERVER_MAX_IMAGE_MB = 20
LOOPBACK = {"localhost", "127.0.0.1", "[::1]", "::1"}


@dataclass(frozen=True)
class Config:
    api_key: str = field(repr=False)
    api_origin: str
    mode: str  # "event" 또는 "general"
    max_image_bytes: int
    extra_models: tuple[str, ...] = ()
    config_dir: Path | None = None

    @property
    def public_console(self) -> bool:
        return self.mode == "general" and self.api_origin == PUBLIC_API_ORIGIN


def key_mode(api_key: str) -> str | None:
    if EVENT_KEY.fullmatch(api_key):
        return "event"
    if GENERAL_KEY.fullmatch(api_key):
        return "general"
    return None


def parse_api_origin(raw: str) -> str | None:
    """https 주소만 받고, 같은 컴퓨터 안의 루프백 주소에 한해 http를 받습니다."""
    try:
        parts = urlsplit(raw.strip())
    except ValueError:
        return None
    if "@" in parts.netloc or parts.query or parts.fragment:
        return None
    try:
        port = parts.port  # 잘못된 포트면 ValueError
    except ValueError:
        return None
    if port == 0 or parts.netloc.endswith(":") or not re.fullmatch(r"[A-Za-z0-9.\-\[\]:]+", parts.netloc):
        return None
    if parts.path not in ("", "/") or not parts.hostname:
        return None
    host = parts.hostname
    netloc = parts.netloc.lower()
    # 기본 포트를 생략한 형태로 맞춥니다. 같은 서버가 다른 출처로 보이면 같은 요청을 다시 접수하게 됩니다
    if (parts.scheme, port) in (("https", 443), ("http", 80)):
        netloc = netloc.rsplit(":", 1)[0]
    if parts.scheme == "https":
        return f"https://{netloc}"
    if parts.scheme == "http" and host in LOOPBACK:
        return f"http://{netloc}"
    return None


MODEL_ID = re.compile(r"[a-zA-Z0-9_.:/-]{1,128}")


def valid_models(value: object) -> tuple[str, ...]:
    """config.json의 models는 문자열 목록만 받습니다. 다른 형식은 무시합니다."""
    if not isinstance(value, list):
        return ()
    return tuple(m for m in value if isinstance(m, str) and MODEL_ID.fullmatch(m))


def config_dir(env: dict[str, str] | None = None) -> Path | None:
    env = os.environ if env is None else env
    override = env.get(ENV_CONFIG_DIR) or os.environ.get(ENV_CONFIG_DIR)
    if override:
        return Path(override)
    try:
        import folder_paths  # ComfyUI 안에서만 있습니다

        return Path(folder_paths.get_user_directory()) / "seoulroute"
    except Exception:
        return None


def _read_file(directory: Path | None) -> dict:
    if directory is None:
        return {}
    path = directory / "config.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SeoulRouteError("config_file_invalid") from exc
    if not isinstance(data, dict):
        raise SeoulRouteError("config_file_invalid")
    return data


def load_config(env: dict[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    directory = config_dir(env)
    env_key = (env.get(ENV_API_KEY) or "").strip()
    env_url = (env.get(ENV_API_URL) or "").strip()
    try:
        file_values = _read_file(directory)
    except SeoulRouteError:
        # 환경 변수에 키가 있으면 깨진 설정 파일 때문에 막지 않습니다
        if not env_key:
            raise
        file_values = {}

    api_key = env_key or str(file_values.get("api_key") or "").strip()
    if not api_key:
        raise SeoulRouteError("config_api_key_missing")
    mode = key_mode(api_key)
    if mode is None:
        raise SeoulRouteError("config_api_key_invalid")

    raw_url = env_url or str(file_values.get("api_url") or "").strip()
    if raw_url:
        origin = parse_api_origin(raw_url)
        if origin is None:
            raise SeoulRouteError("config_api_url_invalid")
    elif mode == "event":
        origin = DEFAULT_EVENT_GATEWAY
    else:
        raise SeoulRouteError("config_api_url_missing")

    max_mb = file_values.get("max_image_mb", DEFAULT_MAX_IMAGE_MB)
    if isinstance(max_mb, bool) or not isinstance(max_mb, int) or not 1 <= max_mb <= SERVER_MAX_IMAGE_MB:
        max_mb = DEFAULT_MAX_IMAGE_MB

    extra_models = valid_models(file_values.get("models"))

    return Config(
        api_key=api_key,
        api_origin=origin,
        mode=mode,
        max_image_bytes=max_mb * 1024 * 1024,
        extra_models=extra_models,
        config_dir=directory,
    )


def video_menu_settings() -> tuple[bool, tuple[str, ...]]:
    """스키마에는 기본 목록 선택과 추가 모델명만 넘깁니다. 네트워크 요청은 하지 않습니다."""
    try:
        config = load_config()
    except SeoulRouteError:
        # 설정 전에는 공개 가격표의 기본 선택지만 보여 줍니다.
        try:
            return True, valid_models(_read_file(config_dir()).get("models"))
        except SeoulRouteError:
            return True, ()
    return config.public_console, config.extra_models
