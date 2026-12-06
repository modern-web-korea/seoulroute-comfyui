from __future__ import annotations

from .messages import text


class SeoulRouteError(Exception):
    """노드가 사용자에게 보여 줄 오류입니다. 서버 원문과 키는 담지 않습니다."""

    def __init__(self, code: str, *, status: int | None = None, job_id: str | None = None, detail: str | None = None):
        self.code = code
        self.status = status
        self.job_id = job_id
        self.detail = detail
        super().__init__(self._render())

    def _render(self) -> str:
        lines = [f"[SeoulRoute] {text(self.code)}", f"code: {self.code}"]
        if self.job_id:
            lines.append(f"job_id: {self.job_id}")
        if self.detail:
            lines.append(self.detail)
        return "\n".join(lines)
