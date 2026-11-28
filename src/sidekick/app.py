"""FastAPI本体: 発話を受け取り、LLM結果をSSEで画面に流す。単一ユーザー・メモリのみ(永続化しない)。"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .images import og_image
from .llm import LLM, LLMError, make_llm

STATIC = Path(__file__).parent / "static"
MAX_TURNS = 30  # LLMに渡す/保持する直近発話数
MAX_MOMENTS = 30  # 画面に残す過去の場面の数
DEBOUNCE_SEC = 0.8  # 連続発話をまとめる待ち時間


class Utterance(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    speaker: Literal["self", "other", "unknown"] = "unknown"


class Session:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm
        self.turns: list[dict] = []
        self.cards: list[dict] = []
        self.topic = ""
        self.note = ""
        self.status = "idle"  # idle | processing | updated | error
        self.error = ""
        self.subscribers: set[asyncio.Queue] = set()
        self.task: asyncio.Task | None = None
        self.seq = 0  # 受け取った発話の通し番号
        self.analyzed_seq = 0  # ここまでの発話は解析に渡した
        self.moments: list[dict] = []  # 「発話 → その時の検索結果」の組。新しい順に積む(古い順で保持)
        self.moment_seq = 0  # ここまでの発話は、いずれかの場面に紐づいた

    def snapshot(self) -> dict:
        return {
            "status": self.status,
            "error": self.error,
            "topic": self.topic,
            "note": self.note,
            "cards": self.cards,
            "turns": self.turns,
            "moments": self.moments,
            "moment_seq": self.moment_seq,
            "llm": self.llm.name,
        }

    def publish(self) -> None:
        data = json.dumps(self.snapshot(), ensure_ascii=False)
        for q in self.subscribers:
            q.put_nowait(data)

    def add_turn(self, u: Utterance) -> None:
        """発話は常に記録する。解析は同時に1つだけ走らせ、走行中の発話は次の回にまとめて渡す。"""
        self.seq += 1
        self.turns.append({"id": uuid.uuid4().hex[:8], "seq": self.seq, "speaker": u.speaker, "text": u.text, "ts": time.time()})
        del self.turns[:-MAX_TURNS]
        self.status = "processing"
        self.error = ""
        self.publish()
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        """未解析の発話が残っている間、解析を繰り返す(検索は中断しない)。"""
        first = True
        while self.analyzed_seq < self.seq:
            if first:
                await asyncio.sleep(DEBOUNCE_SEC)  # 発話の連続をひとまとめにする
                first = False
            upto, since = self.seq, self.analyzed_seq
            result = None
            try:
                result = await self.llm.analyze(list(self.turns), list(self.cards), since)
            except asyncio.CancelledError:
                raise
            except LLMError as e:
                self.analyzed_seq = upto
                self.error = str(e)
                self.status = "error"
            except Exception as e:  # 想定外でも音声入力側を止めない
                self.analyzed_seq = upto
                self.error = f"内部エラー: {type(e).__name__}: {e}"
                self.status = "error"
            else:
                self.analyzed_seq = upto
                if result.topic:
                    self.topic = result.topic
                if result.update:
                    self.cards = [{"id": uuid.uuid4().hex[:8], "image": None, **vars(c)} for c in result.cards]
                    self.note = result.note
                    self._add_moment(upto)
                self.error = ""
                self.status = "updated" if result.update else "idle"
            if self.analyzed_seq < self.seq:
                self.status = "processing"  # まだ未反映の発話がある。結果は出しつつ次へ
            self.publish()
            if result and result.update:
                asyncio.create_task(self._attach_images(list(self.cards)))

    def _add_moment(self, upto: int) -> None:
        """今回のカードを、前の場面以降の発話と組にして残す(画像は同じdictを共有するので後付けも反映される)。"""
        utterances = [
            {"speaker": t["speaker"], "text": t["text"]}
            for t in self.turns
            if self.moment_seq < t["seq"] <= upto
        ]
        self.moments.append(
            {
                "id": uuid.uuid4().hex[:8],
                "ts": time.time(),
                "topic": self.topic,
                "note": self.note,
                "utterances": utterances,
                "cards": list(self.cards),
            }
        )
        del self.moments[:-MAX_MOMENTS]
        self.moment_seq = upto

    async def _attach_images(self, cards: list[dict]) -> None:
        """カード表示後に画像を後付けする(画像待ちで表示を遅らせない)。古いカードは無視。"""
        images = await asyncio.gather(*(og_image(c.get("url")) for c in cards))
        live = {c["id"]: c for c in self.cards}
        changed = False
        for c, img in zip(cards, images):
            if img and c["id"] in live:
                live[c["id"]]["image"] = img
                changed = True
        if changed:
            self.publish()

    def reset(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
        self.turns, self.cards = [], []
        self.analyzed_seq = self.moment_seq = self.seq
        self.moments = []
        self.topic = self.note = self.error = ""
        self.status = "idle"
        self.publish()


@asynccontextmanager
async def lifespan(app: FastAPI):
    llm = make_llm()
    print(f"[sidekick] LLM: {llm.name}")
    app.state.session = Session(llm)
    yield


app = FastAPI(lifespan=lifespan)


@app.post("/api/utterance")
async def post_utterance(u: Utterance, request: Request) -> dict:
    request.app.state.session.add_turn(u)
    return {"ok": True}


@app.post("/api/reset")
async def post_reset(request: Request) -> dict:
    request.app.state.session.reset()
    return {"ok": True}


@app.get("/api/events")
async def events(request: Request) -> StreamingResponse:
    session: Session = request.app.state.session
    q: asyncio.Queue = asyncio.Queue()
    session.subscribers.add(q)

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
            session.subscribers.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
