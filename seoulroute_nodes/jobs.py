"""접수한 작업을 로컬 기록 파일에 남깁니다.

ComfyUI가 재시작되거나 기다리다 멈춘 뒤 같은 입력으로 다시 실행하면, 새 작업을 만들지 않고
앞 접수의 멱등 키나 작업 ID를 이어서 씁니다. 프롬프트와 이미지는 남기지 않고 본문 해시만 남깁니다.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

LOG_NAME = "jobs.jsonl"
# 이 시간보다 오래된 미완료 기록은 이어 쓰지 않습니다(결과 보관 7일보다 짧게).
RESUME_WINDOW = 24 * 3600
# 접수 전 단계에서 끝난 기록입니다. 같은 입력이면 새 키로 새로 접수합니다.
CLOSED = {"downloaded", "failed", "rejected"}


def body_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def record(directory: Path | None, event: str, **fields: object) -> None:
    if directory is None:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        line = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "t": int(time.time()), "event": event, **fields}
        with (directory / LOG_NAME).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        # 기록 실패가 생성을 막지는 않습니다. 작업 ID는 진행 문구와 오류에도 나옵니다.
        pass


def find_open(directory: Path | None, digest: str, now: float | None = None) -> dict | None:
    """같은 본문의 마지막 기록이 아직 끝나지 않았으면 {idempotency_key, job_id?}를 돌려줍니다."""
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
                    state = {"idempotency_key": key, "t": line.get("t")}
                if isinstance(line.get("job_id"), str):
                    state["job_id"] = line["job_id"]
    except OSError:
        return None
    if state is None or not isinstance(state.get("t"), int) or now - state["t"] > RESUME_WINDOW:
        return None
    return state
