"""グラス用の入口の、実行環境に依存しない部分(ADR-G01、G06、G11)。FastAPI と Cloudflare Workers の両方から使う。

- トークンの検証(Access の代わり)と、CORS のヘッダー
- STT の一時キーの発行: 要求の組み立て、応答の読み取り、回数の上限
- 状態のスナップショットを、グラスの表示に要る項目だけに絞る
音声は、ここを通らない。API キーとトークンは、応答にも、ログにも出さない。
"""

from __future__ import annotations

import hmac
import time
from collections import deque
from typing import Callable

PREFIX = "/glass/api/"
MIN_TOKEN_CHARS = 24  # 短いトークンは、推測されうるので受け付けない
DEFAULT_KEYS_PER_HOUR = 30  # 一時キーの発行回数の上限(1つのキーで、最長10分つなげる)

# アプリは別オリジン(Even Hub の WebView など)から呼ぶ。Cookie は使わず、トークンだけで守るので、オリジンは絞らない
CORS_HEADERS = {
    "access-control-allow-origin": "*",
    "access-control-allow-methods": "GET, POST, OPTIONS",
    "access-control-allow-headers": "authorization, content-type",
    "access-control-max-age": "86400",
}

SONIOX_KEY_URL = "https://api.soniox.com/v1/auth/temporary-api-key"
KEY_EXPIRES_SEC = 60  # 接続を始めるまでの猶予。つないだあとは、切れても続く
KEY_SESSION_SEC = 600  # 1つのキーでつなげる長さの上限。続けて使うときは、残りを確かめてから、次のキーを渡す


class STTKeyError(Exception):
    """一時キーを発行できない。`status` は応答の HTTP ステータス、`code` は種類(秘密も、事業者の応答の本文も含まない)。"""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def token_ok(authorization: str | None, expected: str) -> bool:
    """`Authorization: Bearer <トークン>` を検証する。設定が空か短すぎるときは、すべて拒否する。"""
    if len(expected) < MIN_TOKEN_CHARS:
        return False
    scheme, _, given = (authorization or "").partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(given.strip().encode(), expected.encode())


class KeyLimiter:
    """一時キーの発行回数を、直近1時間で数える。失敗した発行も数える(事業者への連打を防ぐため)。"""

    def __init__(self, per_hour: int = DEFAULT_KEYS_PER_HOUR, clock: Callable[[], float] = time.time) -> None:
        self.per_hour, self.clock = per_hour, clock
        self._times: deque[float] = deque()

    def take(self) -> None:
        now = self.clock()
        while self._times and self._times[0] <= now - 3600:
            self._times.popleft()
        if len(self._times) >= self.per_hour:
            raise STTKeyError(429, "stt_key_limit")
        self._times.append(now)


def stt_key_request(provider: str, api_key: str, session_sec: int = KEY_SESSION_SEC) -> tuple[str, dict, dict]:
    """事業者に一時キーを求める要求の (URL, ヘッダー, 本文)。事業者を足すときは、ここと read_stt_key に分岐を足す。"""
    if provider != "soniox":
        raise STTKeyError(400, "stt_provider")
    if not api_key:
        raise STTKeyError(503, "stt_not_configured")
    return (
        SONIOX_KEY_URL,
        {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        {"usage_type": "transcribe_websocket", "expires_in_seconds": KEY_EXPIRES_SEC, "single_use": True,
         "max_session_duration_seconds": session_sec},
    )


def read_stt_key(provider: str, status: int, body: object) -> dict:
    """事業者の応答から、アプリに渡す項目だけを取り出す。事業者のエラーの本文は、アプリに渡さない。"""
    key = body.get("api_key") if isinstance(body, dict) else None
    if not 200 <= status < 300 or not isinstance(key, str) or not key:
        raise STTKeyError(502, "stt_auth" if status in (401, 403) else "stt_upstream")
    return {"provider": provider, "api_key": key, "expires_at": body.get("expires_at")}


def glass_view(snapshot: dict, near_limit: bool = False) -> dict:
    """Session のスナップショットから、グラスに出す項目だけを取り出す。

    最新の場面のカードを、新しい順に3枚まで出す(1画面に収める。会話中にめくる操作はさせない)。発話と過去の場面は送らない。
    出典の URL は、グラスには出さず、Even G2 のアプリがスマホの中の記録に使う。
    """
    moment = (snapshot.get("moments") or [{}])[-1]
    return {
        "status": snapshot.get("status", "idle"),
        "error": snapshot.get("error", ""),
        "topic": moment.get("topic") or snapshot.get("topic", ""),
        "checking": list(snapshot.get("checking") or []),
        "near_limit": near_limit,
        "moment": moment.get("id"),
        "cards": [{k: c.get(k) for k in ("id", "title", "summary", "confidence", "url")} for c in (moment.get("cards") or [])[:3]],
    }
