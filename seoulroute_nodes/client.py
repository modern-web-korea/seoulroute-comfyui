"""SeoulRoute 동영상 API 클라이언트입니다.

규칙은 SeoulRoute MCP 클라이언트(packages/mcp/src/api.ts·tools.ts)를 따릅니다.
- 정해진 출처의 정해진 경로에만 요청하고 리다이렉트를 따라가지 않습니다(키가 다른 곳으로 가지 않게).
- 접수는 늘 Idempotency-Key를 보내고, 결과가 불확실하면 같은 키·같은 본문으로만 다시 보냅니다.
- 서버의 error.message는 보여 주지 않고 error.code로 분기합니다.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from .config import Config
from .errors import SeoulRouteError

JOB_ID = re.compile(r"^vj_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ASSET_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

JSON_LIMIT = 1024 * 1024
DOWNLOAD_LIMIT = 2 * 1024 * 1024 * 1024
TIMEOUT_REQUEST = 30
TIMEOUT_CREATE = 120
TIMEOUT_DOWNLOAD = 15 * 60
CREATE_ATTEMPTS = 4
RETRY_BACKOFF = (2, 5, 10)
USER_AGENT = "seoulroute-comfyui/0.1.0"

FINISHED = {"succeeded", "failed", "cancelled"}

# 서버 오류 코드 → 노드 문구 코드
_CODE_MAP = {
    "unauthenticated": "unauthenticated",
    "event_key_inactive": "unauthenticated",
    "forbidden": "forbidden",
    "event_closed": "forbidden",
    "model_not_allowed": "forbidden",
    "event_key_on_hold": "forbidden",
    "event_on_hold": "forbidden",
    "organization_suspended": "forbidden",
    "media_not_for_sale": "media_not_for_sale",
    "media_model_unavailable": "media_model_unavailable",
    "invalid_media_input": "invalid_media_input",
    "invalid_input": "invalid_input",
    "not_found": "not_found",
    "conflict": "conflict",
    "idempotency_conflict": "conflict",
    "request_too_large": "body_too_large",
    "unsupported_media_type": "unsupported_media_type",
    "rate_limited": "rate_limited",
    "event_limit_nearly_exhausted": "rate_limited",
    "event_budget_nearly_exhausted": "rate_limited",
    "media_upstream_rejected": "media_upstream_rejected",
    "media_intake_paused": "media_intake_paused",
}

Interrupted = Callable[[], bool]


def _never() -> bool:
    return False


def _error_code(body: Any) -> str | None:
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = body["error"].get("code")
        if isinstance(code, str):
            return code
    return None


def map_error(status: int, body: Any, *, scope: str = "create") -> SeoulRouteError:
    code = _error_code(body)
    if code in _CODE_MAP:
        mapped = _CODE_MAP[code]
    elif status == 402:
        mapped = "limit_exceeded"
    elif status == 401:
        mapped = "unauthenticated"
    elif status == 403:
        mapped = "job_forbidden" if scope == "job" else "forbidden"
    elif status == 404:
        mapped = "not_found"
    elif status == 409:
        mapped = "conflict"
    elif status == 413:
        mapped = "body_too_large"
    elif status == 429:
        mapped = "rate_limited"
    elif status == 503:
        mapped = "media_unavailable"
    elif status >= 500:
        mapped = "server_error"
    else:
        mapped = "unexpected_response"
    if scope == "job" and mapped == "forbidden":
        mapped = "job_forbidden"
    detail = None
    if code == "media_upstream_rejected" and isinstance(body, dict):
        notice = body.get("seoulroute")
        if isinstance(notice, dict):
            parts = [f"{k}: {notice[k]}" for k in ("rejection", "field", "next_action") if notice.get(k)]
            detail = ", ".join(parts) or None
    err = SeoulRouteError(mapped, status=status, detail=detail)
    err.server_code = code
    return err


def _uncertain(status: int | None, body: Any) -> bool:
    """접수 결과를 알 수 없는 응답인지 봅니다. 응답이 없거나 5xx이면 불확실합니다."""
    if status is None:
        return True
    code = _error_code(body)
    if code in ("media_intake_paused", "media_upstream_rejected", "media_kind_unavailable"):
        return False
    return status >= 500


async def interruptible_sleep(seconds: float, interrupted: Interrupted) -> None:
    deadline = time.monotonic() + seconds
    while True:
        if interrupted():
            raise SeoulRouteError("interrupted")
        left = deadline - time.monotonic()
        if left <= 0:
            return
        await asyncio.sleep(min(1.0, left))


class SeoulRouteClient:
    def __init__(self, config: Config, session: aiohttp.ClientSession):
        self.config = config
        self.session = session

    def _url(self, path: str) -> str:
        return self.config.api_origin + path

    def _headers(self, extra: dict[str, str] | None = None, *, auth: bool = True) -> dict[str, str]:
        headers = {"user-agent": USER_AGENT, "accept": "application/json"}
        if auth:
            headers["authorization"] = f"Bearer {self.config.api_key}"
        if extra:
            headers.update(extra)
        return headers

    async def _json(self, method: str, path: str, timeout: float, *, scope: str, body: Any = None,
                    headers: dict[str, str] | None = None, auth: bool = True) -> tuple[int, Any]:
        data = None
        hdrs = self._headers(headers, auth=auth)
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["content-type"] = "application/json"
        try:
            async with self.session.request(method, self._url(path), data=data, headers=hdrs,
                                            allow_redirects=False,
                                            timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                if 300 <= resp.status < 400:
                    raise SeoulRouteError("redirect_refused", status=resp.status)
                raw = await resp.content.read(JSON_LIMIT + 1)
                if len(raw) > JSON_LIMIT:
                    raise SeoulRouteError("unexpected_response", status=resp.status)
                try:
                    parsed = json.loads(raw) if raw else None
                except ValueError:
                    parsed = None
                return resp.status, parsed
        except SeoulRouteError:
            raise
        except asyncio.TimeoutError as exc:
            raise SeoulRouteError("timeout") from exc
        except aiohttp.ClientError as exc:
            raise SeoulRouteError("network_error") from exc

    async def create(self, body: dict, idempotency_key: str, *, interrupted: Interrupted = _never,
                     on_retry: Callable[[int, str], Awaitable[None] | None] | None = None) -> dict:
        """접수합니다. 불확실한 결과는 같은 키·같은 본문으로만 다시 보내고, 새 작업을 만들지 않습니다."""
        last_uncertain = False
        last_error: SeoulRouteError | None = None
        for attempt in range(CREATE_ATTEMPTS):
            if attempt:
                wait = RETRY_BACKOFF[min(attempt - 1, len(RETRY_BACKOFF) - 1)]
                if last_error is not None and last_error.code == "conflict":
                    wait = 2
                if on_retry:
                    result = on_retry(attempt, last_error.code if last_error else "")
                    if asyncio.iscoroutine(result):
                        await result
                await interruptible_sleep(wait, interrupted)
            try:
                status, reply = await self._json("POST", "/v1/video/generations", TIMEOUT_CREATE, scope="create",
                                                 body=body, headers={"idempotency-key": idempotency_key})
            except SeoulRouteError as err:
                if err.code in ("timeout", "network_error"):
                    last_uncertain, last_error = True, err
                    continue
                raise
            if status == 202 or status == 200:
                if isinstance(reply, dict) and isinstance(reply.get("id"), str) and JOB_ID.fullmatch(reply["id"]):
                    return reply
                # 접수는 됐는데 응답을 못 읽었다면 결과가 불확실합니다
                last_uncertain, last_error = True, SeoulRouteError("unexpected_response", status=status)
                continue
            err = map_error(status, reply, scope="create")
            if err.code == "conflict":
                last_error = err
                continue
            if status == 429 and getattr(err, "server_code", None) in (None, "rate_limited"):
                last_error = err
                continue
            if _uncertain(status, reply):
                last_uncertain, last_error = True, err
                continue
            raise err
        if last_uncertain:
            raise SeoulRouteError("create_uncertain", detail=f"idempotency_key: {idempotency_key}")
        raise last_error or SeoulRouteError("server_error")

    async def get(self, job_id: str) -> dict:
        if not JOB_ID.fullmatch(job_id):
            raise SeoulRouteError("invalid_job_id")
        status, reply = await self._json("GET", f"/v1/video/generations/{job_id}", TIMEOUT_REQUEST, scope="job")
        if status != 200:
            raise map_error(status, reply, scope="job")
        task = reply.get("task") if isinstance(reply, dict) else None
        if not isinstance(task, dict) or not isinstance(task.get("status"), str):
            raise SeoulRouteError("unexpected_response", status=status)
        return task

    async def wait(self, job_id: str, *, timeout: float, interrupted: Interrupted = _never,
                   on_tick: Callable[[str, float], None] | None = None) -> dict:
        """끝날 때까지 폴링합니다. 처음 세 번은 5초, 그 뒤는 10초 간격입니다."""
        started = time.monotonic()
        polls = 0
        transient = {"network_error", "timeout", "server_error", "media_unavailable", "rate_limited"}
        status = "queued"
        while True:
            try:
                task = await self.get(job_id)
                status = task["status"]
                if status in FINISHED:
                    return task
            except SeoulRouteError as err:
                if err.code not in transient:
                    raise SeoulRouteError(err.code, status=err.status, job_id=job_id) from err
            elapsed = time.monotonic() - started
            if on_tick:
                on_tick(status, elapsed)
            if elapsed >= timeout:
                raise SeoulRouteError("wait_timeout", job_id=job_id)
            polls += 1
            await interruptible_sleep(5 if polls <= 3 else 10, interrupted)

    async def download(self, job_id: str, asset_id: str | None = None, *, interrupted: Interrupted = _never) -> bytes:
        if not JOB_ID.fullmatch(job_id):
            raise SeoulRouteError("invalid_job_id")
        if asset_id is not None and not ASSET_ID.fullmatch(asset_id):
            raise SeoulRouteError("unexpected_response", job_id=job_id)
        path = f"/v1/video/generations/{job_id}/content" + (f"/{asset_id}" if asset_id else "")
        try:
            async with self.session.get(self._url(path), headers=self._headers({"accept": "video/*"}),
                                        allow_redirects=False,
                                        timeout=aiohttp.ClientTimeout(total=TIMEOUT_DOWNLOAD)) as resp:
                if 300 <= resp.status < 400:
                    raise SeoulRouteError("redirect_refused", status=resp.status, job_id=job_id)
                if resp.status != 200:
                    raw = await resp.content.read(JSON_LIMIT)
                    try:
                        parsed = json.loads(raw) if raw else None
                    except ValueError:
                        parsed = None
                    err = map_error(resp.status, parsed, scope="job")
                    raise SeoulRouteError(err.code, status=resp.status, job_id=job_id)
                expected = resp.content_length
                if expected is not None and expected > DOWNLOAD_LIMIT:
                    raise SeoulRouteError("download_too_large", job_id=job_id)
                chunks = bytearray()
                async for chunk in resp.content.iter_chunked(1024 * 1024):
                    if interrupted():
                        raise SeoulRouteError("interrupted", job_id=job_id)
                    chunks.extend(chunk)
                    if len(chunks) > DOWNLOAD_LIMIT:
                        raise SeoulRouteError("download_too_large", job_id=job_id)
                if expected is not None and len(chunks) != expected:
                    raise SeoulRouteError("download_incomplete", job_id=job_id)
                if not chunks:
                    raise SeoulRouteError("download_incomplete", job_id=job_id)
                return bytes(chunks)
        except SeoulRouteError:
            raise
        except asyncio.TimeoutError as exc:
            raise SeoulRouteError("timeout", job_id=job_id) from exc
        except aiohttp.ClientError as exc:
            raise SeoulRouteError("network_error", job_id=job_id) from exc

    async def video_models(self) -> list[dict]:
        """행사 키의 모델 조건(GET /v1/video/models)입니다. 일반 키에는 없는 경로라 빈 목록을 돌려줍니다."""
        if self.config.mode != "event":
            return []
        status, reply = await self._json("GET", "/v1/video/models", TIMEOUT_REQUEST, scope="create")
        if status != 200:
            raise map_error(status, reply)
        data = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(data, list):
            raise SeoulRouteError("unexpected_response", status=status)
        return [m for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)]

    async def event_usage(self) -> dict:
        status, reply = await self._json("GET", "/v1/event/usage", TIMEOUT_REQUEST, scope="job")
        if status != 200:
            raise map_error(status, reply, scope="job")
        if not isinstance(reply, dict):
            raise SeoulRouteError("unexpected_response", status=status)
        return reply
