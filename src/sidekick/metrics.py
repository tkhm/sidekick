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


# Analytics Engine の1件に入れる項目。順番は固定(後から変えない。末尾に足すだけ)。中身(文字列)は入れない。
RUN_DOUBLES = ("total_ms", "to_applied_ms", "wait_ms", "in_tokens", "out_tokens", "searches", "calls", "n_queries", "n_duplicates", "n_cards")
UTT_DOUBLES = ("chars", "heard_ms", "seq")


def to_datapoint(event: dict) -> dict | None:
    """sanitize_event を通した1件を、Analytics Engine の {blobs, doubles, indexes} にする。
    blobs: [種類, 結果, エラーの種類, モデル, 話者] / indexes: [利用者の仮名ID](1つだけ)。"""
    kind = event.get("type")
    user = str(event.get("user", ""))[:96]

    def ms(a, b):
        return round((b - a) * 1000) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else -1

    if kind == "run":
        u, tri, res = event.get("usage") or {}, event.get("triage") or {}, event.get("research") or {}
        ts = event.get("t_start")
        d = [ms(ts, event.get("t_end")), ms(ts, event.get("t_applied")), ms(event.get("t_wait"), ts),
             u.get("in", 0), u.get("out", 0), u.get("searches", 0), u.get("calls", 0),
             tri.get("n_queries", 0), tri.get("n_duplicates", 0), res.get("n_cards", 0)]
        blobs = ["run", event.get("outcome", ""), event.get("error_code", ""), event.get("model", ""), ""]
    elif kind == "utt":
        d = [event.get("chars", 0), event.get("heard_ms") if event.get("heard_ms") is not None else -1, event.get("seq", 0)]
        blobs = ["utt", "", "", "", event.get("speaker", "")]
    else:
        return None
    return {"blobs": blobs, "doubles": [float(x) for x in d], "indexes": [user]}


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
