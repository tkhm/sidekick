"""指標の出口。中身を含まない記録(`privacy.sanitize_event` を通したもの)だけを受け取る。

ローカルでは、日ごとの JSON Lines ファイル(保持日数つき)。ホスト(Workers)では、Analytics Engine に差し替える。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Protocol


class Metrics(Protocol):
    def record(self, event: dict) -> None: ...


class NullMetrics:
    def record(self, event: dict) -> None:
        pass


class MemoryMetrics:
    """テスト用。受け取った記録を、リストに溜める。"""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def record(self, event: dict) -> None:
        self.events.append(event)


class JsonlMetrics:
    def __init__(self, directory: Path, retention_days: int = 60) -> None:
        self.dir = Path(directory)
        self.retention_days = retention_days
        self.dir.mkdir(parents=True, exist_ok=True)
        self._last_cleanup = 0.0
        self.cleanup()

    def record(self, event: dict) -> None:
        path = self.dir / f"metrics-{time.strftime('%Y%m%d')}.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        if time.time() - self._last_cleanup > 86_400:
            self.cleanup()

    def cleanup(self) -> None:
        """保持日数より古い日のファイルを、削除する。"""
        self._last_cleanup = time.time()
        limit = time.time() - self.retention_days * 86_400
        for p in self.dir.glob("metrics-*.jsonl"):
            if p.stat().st_mtime < limit:
                p.unlink(missing_ok=True)


def make_metrics() -> Metrics:
    d = os.environ.get("SIDEKICK_METRICS_DIR")
    if not d:
        return NullMetrics()
    return JsonlMetrics(Path(d), int(os.environ.get("SIDEKICK_METRICS_DAYS", "60")))
