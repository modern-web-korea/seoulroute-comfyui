"""생성·이어 받기 흐름입니다. ComfyUI에 의존하지 않아 단위 시험으로 확인합니다."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import jobs
from .client import SeoulRouteClient
from .errors import SeoulRouteError

# 접수 전에 확정된 실패입니다. 같은 입력으로 다시 실행하면 새 키로 접수합니다.
DEFINITE_BEFORE_ACCEPT = {
    "unauthenticated", "forbidden", "media_not_for_sale", "media_model_unavailable", "invalid_media_input",
    "invalid_input", "body_too_large", "unsupported_media_type", "limit_exceeded", "media_upstream_rejected",
    "media_intake_paused", "rate_limited", "redirect_refused",
}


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
        raise SeoulRouteError("job_outcome_unknown" if code == "outcome_unknown" else "job_failed",
                              job_id=job_id, detail=f"error: {code}" if code else None)
    if status == "cancelled":
        raise SeoulRouteError("job_cancelled", job_id=job_id)
    results = task.get("results") or []
    asset_id = results[0].get("id") if results and isinstance(results[0], dict) else None
    if asset_id is None and not task.get("content"):
        raise SeoulRouteError("no_result", job_id=job_id)
    hooks.progress(f"SeoulRoute: downloading\njob_id: {job_id}")
    return await client.download(job_id, asset_id, dest, interrupted=hooks.interrupted)


async def generate(client: SeoulRouteClient, body: dict, *, log_dir: Path | None, timeout: float,
                   dest: Path, hooks: Hooks) -> Result:
    """접수 → 대기 → 내려받기. 같은 본문의 미완료 접수가 있으면 새로 만들지 않고 이어 씁니다."""
    digest = jobs.body_hash(body)
    model = body.get("model")
    previous = jobs.find_open(log_dir, digest)
    job_id = previous.get("job_id") if previous else None
    resumed = previous is not None

    if job_id is None:
        key = previous["idempotency_key"] if previous else f"comfyui:{uuid.uuid4()}"
        jobs.record(log_dir, "submitting", idempotency_key=key, body_hash=digest, model=model, resumed=resumed)
        hooks.progress("SeoulRoute: resubmitting with the same key" if resumed else "SeoulRoute: submitting")
        try:
            accepted = await client.create(
                body, key, interrupted=hooks.interrupted,
                on_retry=lambda n, code: hooks.progress(f"SeoulRoute: retrying submit ({n}, {code})"))
        except SeoulRouteError as err:
            if err.code in DEFINITE_BEFORE_ACCEPT:
                jobs.record(log_dir, "rejected", idempotency_key=key, body_hash=digest, code=err.code)
            raise
        job_id = accepted["id"]
        jobs.record(log_dir, "accepted", idempotency_key=key, body_hash=digest, job_id=job_id, model=model)
    else:
        hooks.progress(f"SeoulRoute: resuming the accepted job\njob_id: {job_id}")
        key = previous["idempotency_key"]

    try:
        size = await wait_and_download(client, job_id, timeout=timeout, dest=dest, hooks=hooks)
    except SeoulRouteError as err:
        if err.code in ("job_failed", "job_outcome_unknown", "job_cancelled", "no_result", "not_found", "job_forbidden"):
            jobs.record(log_dir, "failed", idempotency_key=key, body_hash=digest, job_id=job_id, code=err.code)
        raise
    jobs.record(log_dir, "downloaded", idempotency_key=key, body_hash=digest, job_id=job_id, bytes=size)
    hooks.progress(f"SeoulRoute: done\njob_id: {job_id}")
    return Result(job_id=job_id, path=dest, size=size, resumed=resumed)
