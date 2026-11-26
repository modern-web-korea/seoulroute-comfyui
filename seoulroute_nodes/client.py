"""SeoulRoute 동영상 API 클라이언트입니다.

규칙은 SeoulRoute MCP 클라이언트(packages/mcp/src/api.ts·tools.ts)를 따릅니다.
- 정해진 출처의 정해진 경로에만 요청하고 리다이렉트를 따라가지 않습니다(키가 다른 곳으로 가지 않게).
- 접수는 늘 Idempotency-Key를 보내고, 결과가 불확실하면 같은 키·같은 본문으로만 다시 보냅니다.
- 서버의 error.message는 보여 주지 않고 error.code로 분기합니다. 서버가 준 다른 값도 계약에 있는 값만 보여 줍니다.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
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

STATUSES = {"queued", "running", "succeeded", "failed", "cancelled"}
FINISHED = {"succeeded", "failed", "cancelled"}
JOB_ERRORS = {"media_failed", "outcome_unknown", "upstream_rejected", "storage_failed", "result_expired", "payload_missing"}

# 거절 안내(seoulroute 블록)에서 보여 줄 수 있는 값입니다(contracts event-video.ts UpstreamRejectionNotice).
REJECTIONS = {"content_policy", "invalid_request", "unsupported_parameter", "other"}
NEXT_ACTIONS = {"change_prompt", "check_settings", "contact_operator"}
FIELD = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,64}$")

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

# 5xx이지만 서버가 접수하지 않았다고 밝힌 코드입니다. 이것 말고는 5xx를 '접수 불확실'로 봅니다.
NOT_ACCEPTED_5XX = {"media_intake_paused", "media_upstream_rejected"}

Interrupted = Callable[[], bool]


def _never() -> bool:
    return False


def _error_code(body: Any) -> str | None:
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = body["error"].get("code")
        if isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,64}", code):
            return code
    return None


def _rejection_detail(body: Any) -> str | None:
    notice = body.get("seoulroute") if isinstance(body, dict) else None
    if not isinstance(notice, dict):
        return None
    parts = []
    if notice.get("rejection") in REJECTIONS:
        parts.append(f"rejection: {notice['rejection']}")
    field = notice.get("field")
    if isinstance(field, str) and FIELD.fullmatch(field):
        parts.append(f"field: {field}")
    if notice.get("next_action") in NEXT_ACTIONS:
        parts.append(f"next_action: {notice['next_action']}")
    return ", ".join(parts) or None


def map_error(status: int, body: Any, *, scope: str = "create", job_id: str | None = None) -> SeoulRouteError:
    code = _error_code(body)
    if code in _CODE_MAP:
        mapped = _CODE_MAP[code]
    elif status == 402:
        mapped = "limit_exceeded"
    elif status == 401:
        mapped = "unauthenticated"
    elif status == 403:
        mapped = "forbidden"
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
    detail = _rejection_detail(body) if code == "media_upstream_rejected" else None
    err = SeoulRouteError(mapped, status=status, job_id=job_id, detail=detail)
    err.server_code = code
    return err


def _uncertain(status: int, body: Any) -> bool:
    """접수 결과를 알 수 없는 응답인지 봅니다. 5xx는 서버가 접수하지 않았다고 밝힌 코드가 아니면 불확실합니다."""
    return status >= 500 and _error_code(body) not in NOT_ACCEPTED_5XX


async def interruptible_sleep(seconds: float, interrupted: Interrupted) -> None:
    deadline = time.monotonic() + seconds
    while True:
        if interrupted():
            raise SeoulRouteError("interrupted")
        left = deadline - time.monotonic()
        if left <= 0:
            return
        await asyncio.sleep(min(1.0, left))


async def read_limited(resp: aiohttp.ClientResponse, limit: int) -> bytes:
    """본문을 끝까지 읽습니다. read(n)은 도착한 만큼만 돌려줄 수 있어 쓰지 않습니다."""
    data = bytearray()
    async for chunk in resp.content.iter_any():
        data.extend(chunk)
        if len(data) > limit:
            raise SeoulRouteError("unexpected_response", status=resp.status)
    return bytes(data)


class SeoulRouteClient:
    def __init__(self, config: Config, session: aiohttp.ClientSession):
        self.config = config
        self.session = session

    def _url(self, path: str) -> str:
        return self.config.api_origin + path

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"user-agent": USER_AGENT, "accept": "application/json",
                   "authorization": f"Bearer {self.config.api_key}"}
        if extra:
            headers.update(extra)
        return headers

    async def _json(self, method: str, path: str, timeout: float, *, body: Any = None,
                    headers: dict[str, str] | None = None) -> tuple[int, Any]:
        data = None
        hdrs = self._headers(headers)
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["content-type"] = "application/json"
        try:
            async with self.session.request(method, self._url(path), data=data, headers=hdrs,
                                            allow_redirects=False,
                                            timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                if 300 <= resp.status < 400:
                    raise SeoulRouteError("redirect_refused", status=resp.status)
                raw = await read_limited(resp, JSON_LIMIT)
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
                     on_retry: Callable[[int, str], None] | None = None) -> dict:
        """접수합니다. 불확실한 결과는 같은 키·같은 본문으로만 다시 보내고, 새 작업을 만들지 않습니다."""
        uncertain = False
        last_error: SeoulRouteError | None = None

        def give_up() -> SeoulRouteError:
            if uncertain:
                return SeoulRouteError("create_uncertain", detail=f"idempotency_key: {idempotency_key}")
            return last_error or SeoulRouteError("server_error")

        for attempt in range(CREATE_ATTEMPTS):
            if attempt:
                wait = 2 if last_error is not None and last_error.code == "conflict" else \
                    RETRY_BACKOFF[min(attempt - 1, len(RETRY_BACKOFF) - 1)]
                if on_retry:
                    on_retry(attempt, last_error.code if last_error else "")
                try:
                    await interruptible_sleep(wait, interrupted)
                except SeoulRouteError:
                    # 앞 시도가 접수됐을 수 있다면 '중단'이 아니라 '접수 불확실'로 알립니다
                    raise give_up() if uncertain else SeoulRouteError("interrupted")
            if interrupted():
                raise give_up() if uncertain else SeoulRouteError("interrupted")
            try:
                status, reply = await self._json("POST", "/v1/video/generations", TIMEOUT_CREATE,
                                                 body=body, headers={"idempotency-key": idempotency_key})
            except SeoulRouteError as err:
                if err.code in ("timeout", "network_error"):
                    uncertain, last_error = True, err
                    continue
                raise
            if status in (200, 202):
                if isinstance(reply, dict) and isinstance(reply.get("id"), str) and JOB_ID.fullmatch(reply["id"]):
                    return reply
                uncertain, last_error = True, SeoulRouteError("unexpected_response", status=status)
                continue
            err = map_error(status, reply, scope="create")
            if err.code == "conflict":
                # 같은 키의 앞 요청이 아직 판정 중일 수 있으므로 접수 여부를 모르는 상태로 봅니다
                uncertain, last_error = True, err
                continue
            if status == 429 and getattr(err, "server_code", None) in (None, "rate_limited"):
                last_error = err
                continue
            if _uncertain(status, reply):
                uncertain, last_error = True, err
                continue
            raise err
        raise give_up()

    async def get(self, job_id: str) -> dict:
        if not JOB_ID.fullmatch(job_id):
            raise SeoulRouteError("invalid_job_id")
        status, reply = await self._json("GET", f"/v1/video/generations/{job_id}", TIMEOUT_REQUEST)
        if status != 200:
            raise map_error(status, reply, scope="job", job_id=job_id)
        task = reply.get("task") if isinstance(reply, dict) else None
        if not isinstance(task, dict) or task.get("status") not in STATUSES:
            raise SeoulRouteError("unexpected_response", status=status, job_id=job_id)
        error = task.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        task["error_code"] = code if code in JOB_ERRORS else ("unknown" if error else None)
        return task

    async def wait(self, job_id: str, *, timeout: float, interrupted: Interrupted = _never,
                   on_tick: Callable[[str, float], None] | None = None) -> dict:
        """끝날 때까지 폴링합니다. 처음 세 번은 5초, 그 뒤는 10초 간격이며 마감 시각을 넘기지 않습니다."""
        started = time.monotonic()
        deadline = started + timeout
        polls = 0
        transient = {"network_error", "timeout", "server_error", "media_unavailable", "rate_limited", "unexpected_response"}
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
            now = time.monotonic()
            if on_tick:
                on_tick(status, now - started)
            if now >= deadline:
                raise SeoulRouteError("wait_timeout", job_id=job_id)
            polls += 1
            try:
                await interruptible_sleep(min(5 if polls <= 3 else 10, deadline - now), interrupted)
            except SeoulRouteError as err:
                raise SeoulRouteError("interrupted", job_id=job_id) from err

    async def download(self, job_id: str, asset_id: str | None, dest: Path, *,
                       interrupted: Interrupted = _never) -> int:
        """결과를 dest 파일로 받습니다. 메모리에 모으지 않습니다."""
        if not JOB_ID.fullmatch(job_id):
            raise SeoulRouteError("invalid_job_id")
        if asset_id is not None and not ASSET_ID.fullmatch(asset_id):
            raise SeoulRouteError("unexpected_response", job_id=job_id)
        path = f"/v1/video/generations/{job_id}/content" + (f"/{asset_id}" if asset_id else "")
        part = dest.with_name(dest.name + ".part")
        try:
            async with self.session.get(self._url(path),
                                        headers=self._headers({"accept": "video/*", "accept-encoding": "identity"}),
                                        allow_redirects=False,
                                        timeout=aiohttp.ClientTimeout(total=TIMEOUT_DOWNLOAD)) as resp:
                if 300 <= resp.status < 400:
                    raise SeoulRouteError("redirect_refused", status=resp.status, job_id=job_id)
                if resp.status != 200:
                    raw = await read_limited(resp, JSON_LIMIT)
                    try:
                        parsed = json.loads(raw) if raw else None
                    except ValueError:
                        parsed = None
                    raise map_error(resp.status, parsed, scope="job", job_id=job_id)
                if not (resp.content_type or "").startswith("video/"):
                    raise SeoulRouteError("unexpected_response", status=resp.status, job_id=job_id)
                expected = resp.content_length
                if expected is not None and expected > DOWNLOAD_LIMIT:
                    raise SeoulRouteError("download_too_large", job_id=job_id)
                encoded = bool(resp.headers.get("content-encoding", "identity").lower() not in ("", "identity"))
                size = 0
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(part, "wb") as fh:
                    async for chunk in resp.content.iter_chunked(1024 * 1024):
                        if interrupted():
                            raise SeoulRouteError("interrupted", job_id=job_id)
                        size += len(chunk)
                        if size > DOWNLOAD_LIMIT:
                            raise SeoulRouteError("download_too_large", job_id=job_id)
                        fh.write(chunk)
                if size == 0 or (expected is not None and not encoded and size != expected):
                    raise SeoulRouteError("download_incomplete", job_id=job_id)
                os.replace(part, dest)
                return size
        except SeoulRouteError:
            raise
        except asyncio.TimeoutError as exc:
            raise SeoulRouteError("timeout", job_id=job_id) from exc
        except aiohttp.ClientError as exc:
            raise SeoulRouteError("network_error", job_id=job_id) from exc
        finally:
            part.unlink(missing_ok=True)

    async def video_models(self) -> list[dict]:
        """행사 키의 모델 조건(GET /v1/video/models)입니다. 일반 키에는 없는 경로라 빈 목록을 돌려줍니다."""
        if self.config.mode != "event":
            return []
        status, reply = await self._json("GET", "/v1/video/models", TIMEOUT_REQUEST)
        if status != 200:
            raise map_error(status, reply)
        data = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(data, list):
            raise SeoulRouteError("unexpected_response", status=status)
        return [m for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)]

    async def event_usage(self) -> dict:
        status, reply = await self._json("GET", "/v1/event/usage", TIMEOUT_REQUEST)
        if status != 200:
            raise map_error(status, reply, scope="job")
        if not isinstance(reply, dict):
            raise SeoulRouteError("unexpected_response", status=status)
        return reply
