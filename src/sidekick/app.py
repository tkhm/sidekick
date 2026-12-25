"""FastAPI の入口(薄いアダプタ)。HTTP/SSE と、ローカルのディスク保存だけを担当する。

解析・状態・重複判定は、session.py / dedupe.py(実行環境に依存しない共通ロジック)にある。
ローカル(full モード)は、利用者1人("local")。SIDEKICK_PRIVACY=strict で、会話の中身を記録・保存しない動作になる。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .images import og_image
from .llm import make_llm
from .metrics import make_metrics
from .privacy import STRICT, mode_from_env
from .session import Session, SessionConfig, SessionLimit, SessionManager, Utterance as CoreUtterance

STATIC = Path(__file__).parent / "static"
ROOT = Path(__file__).resolve().parents[2]
TRACE_DIR = ROOT / "experiments" / "traces"  # 会話の文字を含むので、Git の管理外(.gitignore)。full モードだけ
LOCAL_USER = "local"


class Utterance(BaseModel):
    text: str = Field(min_length=1, max_length=2000)  # 長すぎる文字は、共通ロジックが後ろ側だけを使う
    speaker: Literal["self", "other", "unknown"] = "unknown"
    heard_ms: int | None = Field(default=None, ge=0, le=600_000)
    uid: str | None = Field(default=None, max_length=40)
    provisional: bool = False


class Hub:
    """SSE の購読者(利用者ごと)と、ローカルの保存。"""

    def __init__(self, llm, privacy: str) -> None:
        self.llm, self.privacy = llm, privacy
        self.metrics = make_metrics()
        self.subscribers: dict[str, set[asyncio.Queue]] = {}
        self.started = time.strftime("%Y%m%d-%H%M%S")
        self.last_save = 0.0
        self.sessions = SessionManager(self._make)

    def _make(self, user: str) -> Session:
        def publish(data: str) -> None:
            for q in self.subscribers.get(user, ()):
                q.put_nowait(data)

        return Session(
            self.llm, user=user, publish=publish, fetch_image=og_image, metrics=self.metrics,
            privacy=self.privacy, config=SessionConfig.from_env(),
            on_run_done=None if self.privacy == STRICT else self._autosave,
        )

    # ---- ローカルの保存(full モードだけ)
    def save(self, session: Session, label: str = "", name: str | None = None) -> Path:
        if self.privacy == STRICT:
            raise PermissionError("strict モードでは、保存しません")
        try:
            rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT, timeout=3).stdout.strip()
        except Exception:
            rev = "?"
        TRACE_DIR.mkdir(parents=True, exist_ok=True)
        path = TRACE_DIR / (name or f"{time.strftime('%Y%m%d-%H%M%S')}-{(label or 'trace')[:30].replace('/', '_').replace(' ', '_')}.json")
        data = {"saved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "label": label, "git": rev, **session.export()}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        self.last_save = time.time()
        return path

    def _autosave(self, session: Session) -> None:
        """解析が終わるたびに(5秒以上あけて)書き出す。実験の記録を、うっかり失わないため。"""
        if time.time() - self.last_save >= 5:
            self.save(session, name=f"live-{self.started}.json")


@asynccontextmanager
async def lifespan(app: FastAPI):
    llm = make_llm()
    if os.environ.get("GLASS_TOKEN"):  # グラスから来た発話にだけ、グラス用の基準を使う
        from .glass_llm import with_glass

        llm = with_glass(llm)
    hub = app.state.hub = Hub(llm, mode_from_env())
    print(f"[sidekick] LLM: {llm.name} / privacy: {hub.privacy}")
    yield
    if hub.privacy != STRICT:
        for s in hub.sessions.sessions():
            if s.trace:  # 止めるときも、記録を残す
                hub.save(s, name=f"live-{hub.started}.json")


app = FastAPI(lifespan=lifespan)


def _session(request: Request) -> Session:
    try:
        return request.app.state.hub.sessions.get(LOCAL_USER)
    except SessionLimit as e:
        raise HTTPException(503, str(e))


@app.post("/api/utterance")
async def post_utterance(u: Utterance, request: Request) -> dict:
    _session(request).add_turn(CoreUtterance(**u.model_dump()))
    return {"ok": True}


@app.post("/api/reset")
async def post_reset(request: Request) -> dict:
    _session(request).reset()
    return {"ok": True}


@app.get("/api/events")
async def events(request: Request) -> StreamingResponse:
    session = _session(request)
    subs = request.app.state.hub.subscribers.setdefault(LOCAL_USER, set())
    q: asyncio.Queue = asyncio.Queue()
    subs.add(q)

    async def gen():
        try:
            yield f"data: {json.dumps(session.snapshot(), ensure_ascii=False)}\n\n"
            while not await request.is_disconnected():
                try:
                    data = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            subs.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "glance.html")  # 会話中に横目で見る画面


@app.get("/api/trace")
async def get_trace(request: Request) -> dict:
    return {"now": time.time(), "events": _session(request).trace}


class SaveReq(BaseModel):
    label: str = Field(default="", max_length=60)


@app.post("/api/trace/save")
async def save_trace(req: SaveReq, request: Request) -> dict:
    hub = request.app.state.hub
    if hub.privacy == STRICT:
        raise HTTPException(403, "strict モードでは、保存できません")
    return {"path": str(hub.save(_session(request), req.label).relative_to(ROOT))}


@app.get("/trace")
async def trace_page() -> FileResponse:
    return FileResponse(STATIC / "trace.html")  # 処理の流れを見るデバッグ画面


@app.get("/detail")
async def detail() -> FileResponse:
    return FileResponse(STATIC / "detail.html")  # 詳しい画面(開発・見返し用)


if os.environ.get("GLASS_TOKEN"):  # グラス用の入口(glass/README.md)。設定がなければ、何も足さない
    from . import glass_app

    app.mount("/glass/api", glass_app.make_app(
        utterance_model=Utterance,
        get_session=lambda: app.state.hub.sessions.get(LOCAL_USER),
        subscribers=lambda: app.state.hub.subscribers.setdefault(LOCAL_USER, set()),
    ))

app.mount("/static", StaticFiles(directory=STATIC), name="static")
