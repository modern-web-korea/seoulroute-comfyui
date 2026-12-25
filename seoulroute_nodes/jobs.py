"""접수한 작업을 로컬 기록 파일에 남깁니다.

ComfyUI가 재시작되거나 기다리다 멈춘 뒤, 또는 캐시가 비워진 뒤 같은 입력으로 다시 실행하면
새 작업을 만들지 않고 앞 접수의 멱등 키나 작업 ID를 이어서 씁니다.
프롬프트와 이미지는 남기지 않고 요청 해시만 남깁니다.

기록 종류
- reserved: 이 요청에 쓸 멱등 키를 정함(아직 보내지 않음)
- sent: 접수 시작(같은 실행 안에서 같은 키로 재전송해도 한 번만 기록)
- accepted: 작업 ID를 받음
- downloaded: 결과를 받음(7일 동안 같은 입력이면 다시 받음)
- rejected: 접수 거절(같은 키로 보낸 다른 실행의 답이 없으면 그 키를 유지)
- failed: 작업 실패 확정(같은 입력이면 새 키로 접수)
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

LOG_NAME = "jobs.jsonl"
LOCK_NAME = "jobs.lock"
# 보낸 키만 남은 기록(접수 불확실)은 마지막으로 보낸 시각부터 결과 보관 기간(7일) 동안 같은 키로 다시 보냅니다.
# 서버는 멱등 키를 계속 기억하므로, 응답을 잃은 작업이 있으면 새 비용 없이 그 작업을 돌려줍니다.
RESUME_WINDOW = 7 * 24 * 3600
# 작업 ID를 아는 기록은 결과 보관 기간(7일) 동안, 작업 ID를 받은 시각부터 셉니다.
RESUME_WINDOW_ACCEPTED = 7 * 24 * 3600


class JobLogError(Exception):
    """기록 파일을 읽거나 잠그지 못했습니다. 이때는 접수하지 않습니다."""


def body_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class FileLock:
    """같은 기록 폴더를 쓰는 다른 실행과 '조회 → 키 기록'이 겹치지 않게 합니다.

    OS 잠금(flock·msvcrt)이라 프로세스가 비정상 종료돼도 OS가 풀어 줍니다.
    """

    def __init__(self, directory: Path, timeout: float = 30.0):
        self.path = directory / LOCK_NAME
        self.timeout = timeout
        self.fh = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+b")
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.monotonic() > deadline:
                    self.fh.close()
                    self.fh = None
                    raise JobLogError("lock timeout")
                time.sleep(0.05)

    def release(self) -> None:
        if self.fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()
            self.fh = None


def record(directory: Path, event: str, **fields: object) -> bool:
    """기록에 성공하면 True입니다. 앞 기록이 줄바꿈 없이 끊겼으면 줄 경계를 먼저 복구합니다."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / LOG_NAME
        line = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "t": int(time.time()),
                "event": event, **fields}
        prefix = ""
        if path.is_file() and path.stat().st_size > 0:
            with path.open("rb") as fh:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\n":
                    prefix = "\n"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(prefix + json.dumps(line, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return True
    except OSError:
        return False


def find_open(directory: Path, digest: str, now: float | None = None) -> dict | None:
    """같은 요청의 마지막 기록이 아직 끝나지 않았으면 {idempotency_key, sent, job_id?}를 돌려줍니다.

    기록 파일을 읽지 못하면 JobLogError를 냅니다(없는 파일은 첫 실행으로 봅니다).
    """
    path = directory / LOG_NAME
    if not path.exists():
        return None
    now = time.time() if now is None else now
    # 키별로 상태를 따로 둡니다. 동시에 실행된 다른 키의 종료 기록이 새 키의 기록을 지우지 않게 하려는 것입니다
    states: dict[str, dict] = {}
    sent: Counter[str] = Counter()
    rejected: Counter[str] = Counter()
    exhausted: set[str] = set()
    order: list[str] = []
    try:
        # 손상된 바이트가 있어도 그 줄만 건너뛰도록 대체 문자로 읽습니다
        with path.open(encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(line, dict) or line.get("body_hash") != digest:
                    continue
                key = line.get("idempotency_key")
                t = line.get("t")
                if not isinstance(key, str) or not isinstance(t, int):
                    continue
                state = states.get(key)
                if state is None:
                    state = states[key] = {"idempotency_key": key, "sent": False, "t_reserved": t, "closed": None}
                if state["closed"] == "failed":
                    continue
                if key in order:
                    order.remove(key)
                order.append(key)  # 마지막으로 기록된 키가 뒤에 옵니다
                event = line.get("event")
                if event == "failed":
                    state["closed"] = event
                    continue
                if event == "sent":
                    sent[key] += 1
                    state["sent"], state["t_sent"] = True, t
                elif event == "uncertain" and state["sent"]:
                    state["t_sent"] = t  # 한 실행 안에서 다시 보낸 요청까지 끝난 시각입니다
                elif event == "rejected":
                    rejected[key] += 1
                    if line.get("code") == "media_upstream_rejected":
                        exhausted.add(key)
                # 같은 키를 동시에 보냈다면 접수 확인이 한쪽의 거절보다 우선합니다.
                if event == "accepted" or isinstance(line.get("job_id"), str):
                    state["closed"] = None
                elif event == "rejected" and "job_id" not in state:
                    state["closed"] = event
                if isinstance(line.get("job_id"), str) and "job_id" not in state:
                    state["job_id"], state["t_accepted"] = line["job_id"], t
    except OSError as exc:
        raise JobLogError("read failed") from exc
    for key in reversed(order):
        state = states[key]
        if state["closed"] == "failed":
            continue
        # 한쪽의 거절로 다른 실행의 미확인 접수까지 지우지 않습니다.
        # 키 자체가 소진됐다는 답은 예외이며, 이미 받은 작업 ID는 계속 씁니다.
        if key in exhausted and "job_id" not in state:
            continue
        if state["closed"] == "rejected" and rejected[key] >= sent[key]:
            continue
        state.pop("closed")
        if "job_id" in state:
            if now - state["t_accepted"] <= RESUME_WINDOW_ACCEPTED:
                return state
            continue
        if state["sent"]:
            if now - state["t_sent"] <= RESUME_WINDOW:
                return state
            continue
        # 보내지 않은 키는 언제든 그대로 다시 써도 됩니다
        return state
    return None
