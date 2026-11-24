"""접수한 작업을 로컬 기록 파일에 남깁니다.

ComfyUI가 재시작되거나 기다리다 멈춰도, 이미 접수된 작업을 다시 만들지 않고 Fetch 노드로 받을 수 있게 하려는 것입니다.
프롬프트와 이미지는 남기지 않습니다.
"""

from __future__ import annotations

import json
import time
from pathlib import Path


def record(directory: Path | None, event: str, **fields: object) -> None:
    if directory is None:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **fields}
        with (directory / "jobs.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        # 기록 실패가 생성을 막지는 않습니다. 작업 ID는 노드 출력으로도 남습니다.
        pass
