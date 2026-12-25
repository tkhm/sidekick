"""グラス用の入口(ローカルの FastAPI 版)。Web 版と同じ Session につなぐ。

環境変数 GLASS_TOKEN があるときだけ、app.py が組み込む。Workers 版は worker/src/entry.py にある。
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError

from .glass import CORS_HEADERS, DEFAULT_KEYS_PER_HOUR, KeyLimiter, STTKeyError, glass_view, read_stt_key, stt_key_request, token_ok
from .glass_llm import glass_uid
from .session import Session, SessionLimit, Utterance as CoreUtterance

PING_SEC = 15


def _post_json(url: str, headers: dict, body: dict) -> tuple[int, object]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError):  # 圏外、時間切れ、JSON でない応答
        return 0, None


def _json(obj: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(obj, status, headers={**CORS_HEADERS, "cache-control": "no-store"})


def make_app(*, get_session: Callable[[], Session], subscribers: Callable[[], set], utterance_model) -> FastAPI:
    """PREFIX に載せる、独立した小さなアプリ。検証と CORS を、Web 版のパスにかけないために分ける。"""
    limiter = KeyLimiter(int(os.environ.get("MAX_STT_KEYS_PER_HOUR") or DEFAULT_KEYS_PER_HOUR))
    sub = FastAPI(openapi_url=None)

    @sub.middleware("http")
    async def guard(request: Request, call_next):
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=CORS_HEADERS)
        if not token_ok(request.headers.get("authorization"), os.environ.get("GLASS_TOKEN", "")):
            return _json({"error": "unauthorized"}, 401)
        r = await call_next(request)
        r.headers.update(CORS_HEADERS)
        return r

    @sub.exception_handler(SessionLimit)
    async def limited(_request: Request, _e: SessionLimit) -> JSONResponse:
        return _json({"error": "session_limit"}, 503)

    @sub.post("/utterance")
    async def utterance(request: Request) -> JSONResponse:
        try:
            u = utterance_model.model_validate_json(await request.body())
        except ValidationError:  # 既定の 422 は、送られた文字をそのまま返すので使わない
            return _json({"error": "bad request"}, 400)
        get_session().add_turn(CoreUtterance(**{**u.model_dump(), "uid": glass_uid(u.uid)}))
        return _json({"ok": True})

    @sub.post("/reset")
    async def reset() -> JSONResponse:
        get_session().reset()
        return _json({"ok": True})

    @sub.post("/stt-key")
    async def stt_key(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            provider = str(body.get("provider", "")) if isinstance(body, dict) else ""
        except ValueError:
            provider = ""
        try:
            call = stt_key_request(provider, os.environ.get("SONIOX_API_KEY", ""))
            limiter.take()
            return _json(read_stt_key(provider, *await asyncio.to_thread(_post_json, *call)))
        except STTKeyError as e:
            return _json({"error": e.code}, e.status)

    @sub.get("/events")
    async def events(request: Request) -> StreamingResponse:
        session, subs = get_session(), subscribers()
        q: asyncio.Queue = asyncio.Queue()
        subs.add(q)

        async def gen():
            last = json.dumps(glass_view(session.snapshot()), ensure_ascii=False)
            try:
                yield f"data: {last}\n\n"
                while not await request.is_disconnected():
                    try:
                        data = json.dumps(glass_view(json.loads(await asyncio.wait_for(q.get(), timeout=PING_SEC))), ensure_ascii=False)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    if data != last:  # 発話が増えただけなら、グラスの表示は変わらない
                        last = data
                        yield f"data: {data}\n\n"
            finally:
                subs.discard(q)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    return sub
