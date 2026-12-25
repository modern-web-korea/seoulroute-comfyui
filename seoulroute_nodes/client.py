"""SeoulRoute 동영상 API 클라이언트입니다.

규칙은 SeoulRoute MCP 클라이언트(packages/mcp/src/api.ts·tools.ts)를 따릅니다.
- 정해진 출처의 정해진 경로에만 요청하고 리다이렉트를 따라가지 않습니다(키가 다른 곳으로 가지 않게).
- 접수는 늘 Idempotency-Key를 보내고, 결과가 불확실하면 같은 키·같은 본문으로만 다시 보냅니다.
- 서버의 error.message는 보여 주지 않고 error.code로 분기합니다. 서버가 준 다른 값도 계약에 있는 값만 보여 줍니다.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aiohttp

from .config import MODEL_ID, Config
from .errors import SeoulRouteError

JOB_ID = re.compile(r"^vj_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ASSET_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

JSON_LIMIT = 1024 * 1024
DOWNLOAD_LIMIT = 2 * 1024 * 1024 * 1024
TIMEOUT_REQUEST = 30
TIMEOUT_CREATE = 120
TIMEOUT_DOWNLOAD = 15 * 60
DOWNLOAD_IDLE = 60  # 본문이 이 시간 동안 한 바이트도 오지 않으면 멈춥니다
DOWNLOAD_BACKOFF = (1, 2, 4)
DOWNLOAD_RETRY_STATUSES = {429, 503}
CREATE_ATTEMPTS = 4
RETRY_BACKOFF = (2, 5, 10)
RETRY_AFTER_MAX = 30
POLL_FAILURES_MAX = 6  # 상태 조회가 연달아 이만큼 실패하면 마지막 오류를 알립니다
USER_AGENT = "seoulroute-comfyui/0.1.0"

STATUSES = {"submitting", "reconciling", "queued", "running", "succeeded", "failed", "cancelled"}
FINISHED = {"succeeded", "failed", "cancelled"}
JOB_ERRORS = {"media_failed", "outcome_unknown", "upstream_rejected", "storage_failed", "result_expired", "payload_missing",
              "upstream_busy", "queue_cancelled_by_operator", "queue_cancelled", "event_closed", "event_key_inactive"}

# 거절 안내(seoulroute 블록)에서 보여 줄 수 있는 값입니다(contracts event-video.ts UpstreamRejectionNotice).
REJECTIONS = {"content_policy", "invalid_request", "unsupported_parameter", "other"}
NEXT_ACTIONS = {"change_prompt", "check_settings", "contact_operator"}
# field는 요청 필드 경로(예: metadata.parameters.duration)만 보여 줍니다. 키 길이(43자 이상)는 받지 않습니다.
FIELD = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+|\[[0-9]{1,2}\])*$")
FIELD_MAX = 40

# 서버 오류 코드 → 노드 문구 코드. 계약(public-api.json, event-video.ts)에 있는 코드만 둡니다.
_CODE_MAP = {
    "unauthenticated": "unauthenticated",
    "event_key_inactive": "event_key_inactive",
    "forbidden": "forbidden",
    "event_closed": "event_closed",
    "event_not_started": "event_not_started",
    "media_queue_full": "media_queue_full",
    "idempotency_retry_limit": "retry_limit",
    "model_not_allowed": "model_not_allowed",
    "event_key_on_hold": "event_key_on_hold",
    "event_on_hold": "event_on_hold",
    "organization_suspended": "organization_suspended",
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
    "limit_exceeded": "limit_exceeded",
    "event_limit_exceeded": "event_limit_exceeded",
    "event_budget_exceeded": "limit_exceeded",
    "event_capacity_exceeded": "limit_exceeded",
    "insufficient_balance": "insufficient_balance",
}
KNOWN_CODES = frozenset(_CODE_MAP) | {"media_unavailable", "metering_unavailable", "upstream_capacity_wall",
                                      "configuration_pending", "media_kind_unavailable", "outcome_unknown"}

# 5xx이지만 서버가 접수하지 않았다고 밝힌 코드입니다. 이것 말고는 5xx를 '접수 불확실'로 봅니다.
NOT_ACCEPTED_5XX = {"media_intake_paused", "media_upstream_rejected"}

Interrupted = Callable[[], bool]


def _never() -> bool:
    return False


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _error_code(body: Any) -> str | None:
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = _str(body["error"].get("code"))
        if code and re.fullmatch(r"[a-z0-9_]{1,64}", code):
            return code
    return None


def _rejection_detail(body: Any) -> str | None:
    notice = body.get("seoulroute") if isinstance(body, dict) else None
    if not isinstance(notice, dict):
        return None
    parts = []
    rejection, field, action = _str(notice.get("rejection")), _str(notice.get("field")), _str(notice.get("next_action"))
    if rejection in REJECTIONS:
        parts.append(f"rejection: {rejection}")
    if field and len(field) <= FIELD_MAX and FIELD.fullmatch(field):
        parts.append(f"field: {field}")
    if action in NEXT_ACTIONS:
        parts.append(f"next_action: {action}")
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
    if status == 409 and code == "idempotency_conflict":
        reason = body["error"].get("reason")
        if reason in ("request_mismatch", "retry_limit"):
            mapped = reason
    if scope == "download" and (status in DOWNLOAD_RETRY_STATUSES or mapped in ("media_unavailable", "server_error")):
        mapped = "result_unavailable"
    if scope == "video_models" and code == "configuration_pending":
        mapped = code
    if scope == "general_models" and mapped in ("forbidden", "not_found", "model_not_allowed"):
        mapped = "general_models_unavailable"
    if scope in ("job", "download") and mapped == "forbidden":
        mapped = "job_forbidden"
    detail = _rejection_detail(body) if code == "media_upstream_rejected" else None
    err = SeoulRouteError(mapped, status=status, job_id=job_id, detail=detail)
    err.server_code = code
    # 계약에 있는 코드로 확정된 거절인지 표시합니다. 모르는 코드는 확정 거절로 보지 않습니다.
    err.known = code in KNOWN_CODES
    return err


def _uncertain(status: int, body: Any) -> bool:
    """접수 결과를 알 수 없는 응답인지 봅니다. 5xx는 서버가 접수하지 않았다고 밝힌 코드가 아니면 불확실합니다."""
    code = _error_code(body)
    # 서버가 결과를 모른다고 밝힌 응답은 상태 코드와 상관없이 불확실합니다
    return code == "outcome_unknown" or (status >= 500 and code not in NOT_ACCEPTED_5XX)


def _retry_after(headers) -> float | None:
    raw = headers.get("retry-after") if headers is not None else None
    try:
        value = float(raw) if raw is not None else None
    except ValueError:
        return None
    if value is None or not math.isfinite(value):
        return None
    return min(max(value, 0.0), RETRY_AFTER_MAX)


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
                    headers: dict[str, str] | None = None) -> tuple[int, Any, float | None]:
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
                return resp.status, parsed, _retry_after(resp.headers)
        except SeoulRouteError:
            raise
        except asyncio.TimeoutError as exc:
            raise SeoulRouteError("timeout") from exc
        except aiohttp.ClientError as exc:
            raise SeoulRouteError("network_error") from exc

    async def create(self, body: dict, idempotency_key: str, *, interrupted: Interrupted = _never,
                     previously_uncertain: bool = False,
                     on_retry: Callable[[int, str], None] | None = None) -> dict:
        """접수합니다. 불확실한 결과는 같은 키·같은 본문으로만 다시 보내고, 새 작업을 만들지 않습니다.

        previously_uncertain은 앞 실행에서 같은 키의 접수 결과를 모른 채 끝났다는 뜻입니다.
        """
        uncertain = previously_uncertain
        last_error: SeoulRouteError | None = None
        wait_hint: float | None = None

        def give_up(final: SeoulRouteError | None = None) -> SeoulRouteError:
            # 앞 시도가 접수됐을 수 있으면, 뒤에 받은 오류가 확정 오류여도 '접수 불확실'로 알립니다.
            # 그래야 다시 실행할 때 같은 키로 보내 두 번째 유료 작업을 만들지 않습니다.
            if uncertain:
                last = f", last: {final.code}" if final is not None else ""
                return SeoulRouteError("create_uncertain", detail=f"idempotency_key: {idempotency_key}{last}")
            return final or last_error or SeoulRouteError("server_error")

        for attempt in range(CREATE_ATTEMPTS):
            if attempt:
                if wait_hint is not None:
                    wait = wait_hint
                elif last_error is not None and last_error.code == "conflict":
                    wait = 2
                else:
                    wait = RETRY_BACKOFF[min(attempt - 1, len(RETRY_BACKOFF) - 1)]
                if on_retry:
                    on_retry(attempt, last_error.code if last_error else "")
                try:
                    await interruptible_sleep(wait, interrupted)
                except SeoulRouteError:
                    raise give_up() if uncertain else SeoulRouteError("interrupted")
            if interrupted():
                raise give_up() if uncertain else SeoulRouteError("interrupted")
            wait_hint = None
            try:
                status, reply, retry_after = await self._json(
                    "POST", "/v1/video/generations", TIMEOUT_CREATE, body=body,
                    headers={"idempotency-key": idempotency_key})
            except SeoulRouteError as err:
                # 요청을 보낸 뒤 응답을 받지 못했거나 읽지 못한 경우(크기 상한 초과 포함)는 접수됐을 수 있습니다
                if err.code in ("timeout", "network_error", "unexpected_response"):
                    uncertain, last_error = True, err
                    continue
                raise give_up(err)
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
            if status == 429 and err.server_code in (None, "rate_limited"):
                last_error, wait_hint = err, retry_after
                continue
            if _uncertain(status, reply):
                uncertain, last_error = True, err
                continue
            if err.server_code == "media_upstream_rejected":
                # 같은 키에 대한 서버의 확정 답입니다(키 소진). 앞 시도가 불확실했어도 거절로 끝냅니다
                raise err
            raise give_up(err)
        raise give_up()

    async def get(self, job_id: str, *, timeout: float = TIMEOUT_REQUEST) -> dict:
        if not JOB_ID.fullmatch(job_id):
            raise SeoulRouteError("invalid_job_id")
        status, reply, _ = await self._json("GET", f"/v1/video/generations/{job_id}", timeout)
        if status != 200:
            raise map_error(status, reply, scope="job", job_id=job_id)
        task = reply.get("task") if isinstance(reply, dict) else None
        if not isinstance(task, dict) or _str(task.get("status")) not in STATUSES:
            raise SeoulRouteError("unexpected_response", status=status, job_id=job_id)
        error = task.get("error")
        code = _str(error.get("code")) if isinstance(error, dict) else None
        task["error_code"] = code if code in JOB_ERRORS else ("unknown" if error else None)
        results = task.get("results")
        task["asset_ids"] = [r["id"] for r in results if isinstance(r, dict) and isinstance(r.get("id"), str)
                             and ASSET_ID.fullmatch(r["id"])] if isinstance(results, list) else []
        return task

    async def wait(self, job_id: str, *, timeout: float, interrupted: Interrupted = _never,
                   on_tick: Callable[[str, float], None] | None = None) -> dict:
        """끝날 때까지 폴링합니다. 처음 세 번은 5초, 그 뒤는 10초 간격이며 마감 시각을 넘기지 않습니다."""
        started = time.monotonic()
        deadline = started + timeout
        polls = failures = 0
        transient = {"network_error", "timeout", "server_error", "media_unavailable", "rate_limited", "unexpected_response"}
        status = "queued"
        while True:
            if interrupted():
                raise SeoulRouteError("interrupted", job_id=job_id)
            left = deadline - time.monotonic()
            try:
                task = await self.get(job_id, timeout=max(1.0, min(TIMEOUT_REQUEST, left)))
                failures = 0
                status = task["status"]
                if status in FINISHED:
                    return task
            except SeoulRouteError as err:
                failures += 1
                if err.code not in transient or failures >= POLL_FAILURES_MAX:
                    raise SeoulRouteError(err.code, status=err.status, job_id=job_id) from err
                status = f"retrying ({err.code})"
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
        """결과를 dest 파일로 받습니다. 메모리에 모으지 않고 dest.part에 쓴 뒤 옮깁니다."""
        if not JOB_ID.fullmatch(job_id):
            raise SeoulRouteError("invalid_job_id")
        if asset_id is not None and not (isinstance(asset_id, str) and ASSET_ID.fullmatch(asset_id)):
            raise SeoulRouteError("unexpected_response", job_id=job_id)
        path = f"/v1/video/generations/{job_id}/content" + (f"/{asset_id}" if asset_id else "")
        delays = iter(DOWNLOAD_BACKOFF)
        while True:
            if interrupted():
                raise SeoulRouteError("interrupted", job_id=job_id)
            try:
                return await self._download_once(job_id, path, dest, interrupted)
            except SeoulRouteError as err:
                delay = next(delays, None)
                if err.status not in DOWNLOAD_RETRY_STATUSES or delay is None:
                    raise
                delay = max(delay, getattr(err, "retry_after", None) or 0)
            try:
                await interruptible_sleep(delay, interrupted)
            except SeoulRouteError as err:
                raise SeoulRouteError("interrupted", job_id=job_id) from err

    async def _download_once(self, job_id: str, path: str, dest: Path, interrupted: Interrupted) -> int:
        part = dest.with_name(dest.name + ".part")
        try:
            async with self.session.get(self._url(path),
                                        headers=self._headers({"accept": "video/*", "accept-encoding": "identity"}),
                                        allow_redirects=False,
                                        timeout=aiohttp.ClientTimeout(total=TIMEOUT_DOWNLOAD)) as resp:
                if 300 <= resp.status < 400:
                    raise SeoulRouteError("redirect_refused", status=resp.status, job_id=job_id)
                if resp.status in DOWNLOAD_RETRY_STATUSES:
                    err = map_error(resp.status, None, scope="download", job_id=job_id)
                    err.retry_after = _retry_after(resp.headers)
                    raise err
                if resp.status != 200:
                    raw = await read_limited(resp, JSON_LIMIT)
                    try:
                        parsed = json.loads(raw) if raw else None
                    except ValueError:
                        parsed = None
                    raise map_error(resp.status, parsed, scope="download", job_id=job_id)
                if (resp.content_type or "").lower() != "video/mp4":
                    raise SeoulRouteError("unexpected_response", status=resp.status, job_id=job_id)
                expected = resp.content_length
                if expected is not None and expected > DOWNLOAD_LIMIT:
                    raise SeoulRouteError("download_too_large", job_id=job_id)
                encoded = resp.headers.get("content-encoding", "identity").lower() not in ("", "identity")
                size = 0
                idle = 0.0
                dest.parent.mkdir(parents=True, exist_ok=True)
                with open(part, "wb") as fh:
                    while True:
                        if interrupted():
                            raise SeoulRouteError("interrupted", job_id=job_id)
                        try:
                            # 본문이 멈춰도 1초마다 중단 여부를 확인합니다
                            chunk = await asyncio.wait_for(resp.content.readany(), 1.0)
                        except asyncio.TimeoutError:
                            idle += 1.0
                            if idle >= DOWNLOAD_IDLE:
                                raise SeoulRouteError("timeout", job_id=job_id)
                            continue
                        if not chunk:
                            break
                        idle = 0.0
                        size += len(chunk)
                        if size > DOWNLOAD_LIMIT:
                            raise SeoulRouteError("download_too_large", job_id=job_id)
                        fh.write(chunk)
                if size == 0 or (expected is not None and not encoded and size != expected):
                    raise SeoulRouteError("download_incomplete", job_id=job_id)
                os.replace(part, dest)
                return size
        except SeoulRouteError as err:
            if err.job_id is None:
                # 다운로드 단계의 모든 오류에 이어 받을 job_id를 남깁니다
                raise SeoulRouteError(err.code, status=err.status, job_id=job_id, detail=err.detail) from err
            raise
        except asyncio.TimeoutError as exc:
            raise SeoulRouteError("timeout", job_id=job_id) from exc
        except aiohttp.ClientError as exc:
            raise SeoulRouteError("network_error", job_id=job_id) from exc
        except OSError as exc:
            # 디스크 공간 부족 같은 로컬 오류에도 이어 받을 job_id를 남깁니다
            raise SeoulRouteError("download_failed", job_id=job_id) from exc
        finally:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass

    async def general_models(self) -> list[str]:
        """콘솔 키를 확인하고 일반 중계 모델 ID만 읽습니다. 동영상 권한과는 별개입니다."""
        status, reply, _ = await self._json("GET", "/v1/models", TIMEOUT_REQUEST)
        if status != 200:
            raise map_error(status, reply, scope="general_models")
        data = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(data, list):
            raise SeoulRouteError("unexpected_response", status=status)
        return [m["id"] for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)
                and MODEL_ID.fullmatch(m["id"]) and self.config.api_key not in m["id"]]

    async def video_models(self) -> list[dict]:
        """행사 키의 모델 조건(GET /v1/video/models)입니다. 일반 키에는 없는 경로라 빈 목록을 돌려줍니다."""
        if self.config.mode != "event":
            return []
        status, reply, _ = await self._json("GET", "/v1/video/models", TIMEOUT_REQUEST)
        if status != 200:
            raise map_error(status, reply, scope="video_models")
        data = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(data, list):
            raise SeoulRouteError("unexpected_response", status=status)
        return [m for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)]

    async def event_usage(self) -> dict:
        status, reply, _ = await self._json("GET", "/v1/event/usage", TIMEOUT_REQUEST)
        if status != 200:
            raise map_error(status, reply)
        if not isinstance(reply, dict):
            raise SeoulRouteError("unexpected_response", status=status)
        return reply
