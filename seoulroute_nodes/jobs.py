"""접수한 작업을 로컬 기록 파일에 남깁니다.

ComfyUI가 재시작되거나 기다리다 멈춘 뒤, 또는 캐시가 비워진 뒤 같은 입력으로 다시 실행하면
새 작업을 만들지 않고 앞 접수의 멱등 키나 작업 ID를 이어서 씁니다.
프롬프트와 이미지는 남기지 않고 요청 해시만 남깁니다.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
from datetime import datetime
from pathlib import Path

LOG_NAME = "jobs.jsonl"
LOCK_NAME = "jobs.lock"
# 키만 남은 기록(접수 불확실)은 서버가 멱등 키를 기억할 만한 24시간까지만 같은 키로 다시 보냅니다.
RESUME_WINDOW = 24 * 3600
# 작업 ID를 아는 기록은 결과 보관 기간(7일) 동안 조회만으로 이어 받습니다. 성공한 작업도 다시 받습니다.
RESUME_WINDOW_ACCEPTED = 7 * 24 * 3600
# 이 기록으로 끝난 요청은 같은 입력이면 새 키로 새로 접수합니다.
CLOSED = {"failed", "rejected"}
LOCK_STALE = 120


def body_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


@contextlib.contextmanager
def locked(directory: Path | None, timeout: float = 30.0):
    """같은 기록 폴더를 쓰는 다른 실행과 '조회 → 키 기록'이 겹치지 않게 합니다(모든 OS에서 동작하는 잠금 파일)."""
    if directory is None:
        yield
        return
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / LOCK_NAME
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE:
                    lock.unlink(missing_ok=True)  # 비정상 종료로 남은 잠금
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("job log lock")
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            lock.unlink(missing_ok=True)
        except OSError:
            pass


def record(directory: Path | None, event: str, **fields: object) -> bool:
    """기록에 성공하면 True입니다. 폴더가 없으면(ComfyUI 밖) 기록하지 않고 True를 돌려줍니다."""
    if directory is None:
        return True
    try:
        directory.mkdir(parents=True, exist_ok=True)
        line = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "t": int(time.time()),
                "event": event, **fields}
        with (directory / LOG_NAME).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except OSError:
        return False


def find_open(directory: Path | None, digest: str, now: float | None = None) -> dict | None:
    """같은 요청의 마지막 기록이 아직 끝나지 않았으면 {idempotency_key, job_id?, t}를 돌려줍니다."""
    if directory is None:
        return None
    path = directory / LOG_NAME
    if not path.is_file():
        return None
    now = time.time() if now is None else now
    state: dict | None = None
    try:
        with path.open(encoding="utf-8") as fh:
            for raw in fh:
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(line, dict) or line.get("body_hash") != digest:
                    continue
                if line.get("event") in CLOSED:
                    state = None
                    continue
                key = line.get("idempotency_key")
                if not isinstance(key, str):
                    continue
                if state is None or state.get("idempotency_key") != key:
                    state = {"idempotency_key": key}
                if isinstance(line.get("t"), int):
                    state["t"] = line["t"]  # 같은 키의 마지막 기록 시각
                if isinstance(line.get("job_id"), str):
                    state["job_id"] = line["job_id"]
    except OSError:
        return None
    if state is None or not isinstance(state.get("t"), int):
        return None
    window = RESUME_WINDOW_ACCEPTED if "job_id" in state else RESUME_WINDOW
    if now - state["t"] > window:
        return None
    return state
