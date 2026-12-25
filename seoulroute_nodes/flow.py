"""생성·이어 받기 흐름입니다. ComfyUI에 의존하지 않아 단위 시험으로 확인합니다."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import jobs
from .client import SeoulRouteClient
from .errors import SeoulRouteError

# 서버가 보낸 원래 오류 코드가 이 목록에 있을 때만 거절로 기록합니다.
# 같은 키로 보낸 다른 실행까지 확인해야 기록을 닫을 수 있습니다(jobs.find_open).
DEFINITE_SERVER_CODES = {
    "media_queue_full", "media_intake_paused", "event_not_started",
    "unauthenticated", "event_key_inactive", "forbidden", "event_closed", "model_not_allowed", "event_key_on_hold",
    "event_on_hold", "organization_suspended", "media_not_for_sale", "media_model_unavailable",
    "invalid_media_input", "invalid_input", "request_too_large", "unsupported_media_type", "limit_exceeded",
    "event_limit_exceeded", "event_budget_exceeded", "event_capacity_exceeded", "insufficient_balance",
    "media_upstream_rejected", "rate_limited", "event_limit_nearly_exhausted", "event_budget_nearly_exhausted",
}
# 서버가 작업을 실패로 끝냈고 다시 만들어도 되는 경우만 기록을 닫습니다. 결과 불명·취소·결과 없음은
# 비용이 잡혔을 수 있어 닫지 않습니다(같은 입력이면 같은 결과를 보여 주고, 새로 만들려면 seed를 바꿈).
FINAL_JOB_FAILURES = {"media_failed", "upstream_busy", "queue_cancelled_by_operator", "queue_cancelled",
                      "upstream_rejected", "event_closed", "event_key_inactive", "payload_missing"}


class _FinalJobFailure(SeoulRouteError):
    """작업 자체가 실패로 끝났습니다. 같은 코드의 조회·내려받기 거절과 구분합니다."""


@dataclass
class Hooks:
    interrupted: Callable[[], bool] = lambda: False
    progress: Callable[[str], None] = lambda message: None


@dataclass
class Result:
    job_id: str
    path: Path
    size: int
    resumed: bool


def _tick(hooks: Hooks, job_id: str):
    return lambda status, elapsed: hooks.progress(f"SeoulRoute: {status}, {int(elapsed)}s\njob_id: {job_id}")


async def wait_and_download(client: SeoulRouteClient, job_id: str, *, timeout: float, dest: Path,
                            hooks: Hooks) -> int:
    task = await client.wait(job_id, timeout=timeout, interrupted=hooks.interrupted, on_tick=_tick(hooks, job_id))
    status = task["status"]
    code = task.get("error_code")
    if status == "failed":
        if code in FINAL_JOB_FAILURES:
            if code == "media_failed":
                raise _FinalJobFailure("job_failed", job_id=job_id, detail=f"error: {code}")
            raise _FinalJobFailure(code, job_id=job_id)
        if code in ("result_expired", "storage_failed"):
            raise SeoulRouteError(code, job_id=job_id)
        raise SeoulRouteError("job_outcome_unknown", job_id=job_id, detail=f"error: {code}" if code else None)
    if status == "cancelled":
        raise SeoulRouteError("job_cancelled", job_id=job_id)
    assets = task.get("asset_ids") or []
    content = task.get("content")
    if not assets and not (isinstance(content, dict) and isinstance(content.get("url"), str)):
        raise SeoulRouteError("no_result", job_id=job_id)
    hooks.progress(f"SeoulRoute: downloading\njob_id: {job_id}")
    # 자산 ID가 없으면 첫 결과를 주는 /content를 씁니다(계약에 있는 경로)
    return await client.download(job_id, assets[0] if assets else None, dest, interrupted=hooks.interrupted)


def request_digest(client: SeoulRouteClient, body: dict) -> str:
    """출처와 키가 다르면 다른 요청으로 봅니다. 키 원문 대신 짧은 지문만 섞습니다."""
    fingerprint = hashlib.sha256(client.config.api_key.encode("utf-8")).hexdigest()[:16]
    return jobs.body_hash({"origin": client.config.api_origin, "key": fingerprint, "body": body})


async def _record(directory: Path, event: str, **fields: object) -> bool:
    """잠금 안에서 기록합니다. Windows는 추가 쓰기가 원자적이지 않아 다른 실행과 줄이 겹칠 수 있습니다."""
    lock = jobs.FileLock(directory)
    try:
        await asyncio.to_thread(lock.acquire)
    except (OSError, jobs.JobLogError):
        return False
    try:
        return jobs.record(directory, event, **fields)
    finally:
        lock.release()


def _require_dir(log_dir: Path | None) -> Path:
    if log_dir is None:
        # 기록 없이 접수하면 연결이 끊겼을 때 같은 작업을 이어 받을 수 없습니다
        raise SeoulRouteError("job_log_unwritable")
    return log_dir


def find_previous(client: SeoulRouteClient, body: dict, log_dir: Path | None) -> dict | None:
    """같은 요청의 열린 기록입니다. 노드는 이 값이 있으면 현재 모델 조건 검사를 건너뜁니다."""
    try:
        return jobs.find_open(_require_dir(log_dir), request_digest(client, body))
    except jobs.JobLogError as exc:
        raise SeoulRouteError("job_log_unwritable") from exc


async def generate(client: SeoulRouteClient, body: dict, *, log_dir: Path | None, timeout: float,
                   dest: Path, hooks: Hooks) -> Result:
    """접수 → 대기 → 내려받기. 같은 요청의 미완료·최근 성공 기록이 있으면 새로 만들지 않고 이어 씁니다."""
    directory = _require_dir(log_dir)
    digest = request_digest(client, body)
    model = body.get("model")

    lock = jobs.FileLock(directory)
    try:
        await asyncio.to_thread(lock.acquire)
    except (OSError, jobs.JobLogError) as exc:
        raise SeoulRouteError("job_log_unwritable") from exc
    try:
        try:
            previous = jobs.find_open(directory, digest)
        except jobs.JobLogError as exc:
            raise SeoulRouteError("job_log_unwritable") from exc
        job_id = previous.get("job_id") if previous else None
        resumed = previous is not None
        sent_before = bool(previous and previous.get("sent"))
        key = previous["idempotency_key"] if previous else f"comfyui:{uuid.uuid4()}"
        if job_id is None:
            # create 안의 재전송은 같은 접수이므로 실행마다 sent를 한 번만 남깁니다.
            if not jobs.record(directory, "reserved", idempotency_key=key, body_hash=digest, model=model) or \
                    not jobs.record(directory, "sent", idempotency_key=key, body_hash=digest):
                raise SeoulRouteError("job_log_unwritable")
    finally:
        lock.release()

    if job_id is None:
        hooks.progress("SeoulRoute: resubmitting with the same key" if sent_before else "SeoulRoute: submitting")
        try:
            accepted = await client.create(
                body, key, interrupted=hooks.interrupted, previously_uncertain=sent_before,
                on_retry=lambda n, code: hooks.progress(f"SeoulRoute: retrying submit ({n}, {code})"))
        except SeoulRouteError as err:
            if err.code == "create_uncertain":
                await _record(directory, "uncertain", idempotency_key=key, body_hash=digest)
            elif getattr(err, "server_code", None) in DEFINITE_SERVER_CODES:
                await _record(directory, "rejected", idempotency_key=key, body_hash=digest, code=err.server_code)
            raise
        job_id = accepted["id"]
        resumed = resumed or accepted.get("replayed") is True
        await _record(directory, "accepted", idempotency_key=key, body_hash=digest, job_id=job_id, model=model)
    else:
        hooks.progress(f"SeoulRoute: resuming the accepted job\njob_id: {job_id}")

    try:
        size = await wait_and_download(client, job_id, timeout=timeout, dest=dest, hooks=hooks)
    except _FinalJobFailure as err:
        await _record(directory, "failed", idempotency_key=key, body_hash=digest, job_id=job_id, code=err.code)
        raise
    await _record(directory, "downloaded", idempotency_key=key, body_hash=digest, job_id=job_id, bytes=size)
    hooks.progress(f"SeoulRoute: done\njob_id: {job_id}")
    return Result(job_id=job_id, path=dest, size=size, resumed=resumed)
