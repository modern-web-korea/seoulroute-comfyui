"""생성·이어 받기 흐름입니다. ComfyUI에 의존하지 않아 단위 시험으로 확인합니다."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import jobs
from .client import SeoulRouteClient
from .errors import SeoulRouteError

# 접수 전에 확정된 실패입니다. 계약에 있는 코드로 받았을 때만 기록을 닫고, 같은 입력이면 새 키로 접수합니다.
DEFINITE_BEFORE_ACCEPT = {
    "unauthenticated", "forbidden", "media_not_for_sale", "media_model_unavailable", "invalid_media_input",
    "invalid_input", "body_too_large", "unsupported_media_type", "limit_exceeded", "media_upstream_rejected",
    "media_intake_paused", "rate_limited",
}
# 서버가 작업을 끝냈다고 확정한 실패입니다. 조회·다운로드 실패(권한, 연결, 디스크)는 기록을 닫지 않습니다.
FINAL_JOB_FAILURES = {"job_failed", "job_outcome_unknown", "job_cancelled", "no_result"}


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


async def generate(client: SeoulRouteClient, body: dict, *, log_dir: Path | None, timeout: float,
                   dest: Path, hooks: Hooks) -> Result:
    """접수 → 대기 → 내려받기. 같은 요청의 미완료·최근 성공 기록이 있으면 새로 만들지 않고 이어 씁니다."""
    digest = request_digest(client, body)
    model = body.get("model")

    try:
        lock = jobs.locked(log_dir)
        lock.__enter__()
    except (OSError, TimeoutError) as exc:
        raise SeoulRouteError("job_log_unwritable") from exc
    try:
        previous = jobs.find_open(log_dir, digest)
        job_id = previous.get("job_id") if previous else None
        resumed = previous is not None
        key = previous["idempotency_key"] if previous else f"comfyui:{uuid.uuid4()}"
        if job_id is None:
            # 키를 남기지 못하면 접수하지 않습니다. 응답이 끊겼을 때 같은 키로 이어 보낼 수 없기 때문입니다
            if not jobs.record(log_dir, "submitting", idempotency_key=key, body_hash=digest, model=model,
                               resumed=resumed):
                raise SeoulRouteError("job_log_unwritable")
    finally:
        lock.__exit__(None, None, None)

    if job_id is None:
        hooks.progress("SeoulRoute: resubmitting with the same key" if resumed else "SeoulRoute: submitting")
        try:
            accepted = await client.create(
                body, key, interrupted=hooks.interrupted, previously_uncertain=resumed,
                on_retry=lambda n, code: hooks.progress(f"SeoulRoute: retrying submit ({n}, {code})"))
        except SeoulRouteError as err:
            if err.code in DEFINITE_BEFORE_ACCEPT and getattr(err, "known", False):
                jobs.record(log_dir, "rejected", idempotency_key=key, body_hash=digest, code=err.code)
            raise
        job_id = accepted["id"]
        jobs.record(log_dir, "accepted", idempotency_key=key, body_hash=digest, job_id=job_id, model=model)
    else:
        hooks.progress(f"SeoulRoute: resuming the accepted job\njob_id: {job_id}")

    try:
        size = await wait_and_download(client, job_id, timeout=timeout, dest=dest, hooks=hooks)
    except SeoulRouteError as err:
        if err.code in FINAL_JOB_FAILURES:
            jobs.record(log_dir, "failed", idempotency_key=key, body_hash=digest, job_id=job_id, code=err.code)
        raise
    jobs.record(log_dir, "downloaded", idempotency_key=key, body_hash=digest, job_id=job_id, bytes=size)
    hooks.progress(f"SeoulRoute: done\njob_id: {job_id}")
    return Result(job_id=job_id, path=dest, size=size, resumed=resumed)
