"""FastAPI本体: 発話を受け取り、LLM結果をSSEで画面に流す。単一ユーザー・メモリのみ(永続化しない)。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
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
ROOT = Path(__file__).resolve().parents[2]
TRACE_DIR = ROOT / "experiments" / "traces"  # 会話の文字を含むので、Git の管理外(.gitignore)
MAX_TURNS = 30  # LLMに渡す/保持する直近発話数
MAX_MOMENTS = 30  # 画面に残す過去の場面の数
DEBOUNCE_SEC = 0.5  # 連続発話をまとめる待ち時間
# 最後の発話からこの時間が空いたら、次の発話で新しい会話として始める(履歴を持ち越さない)。0 で無効(手動のみ)
NEW_CONVERSATION_SEC = float(os.environ.get("SIDEKICK_NEW_CONVERSATION_MIN", "10")) * 60
MAX_INFLIGHT = 2  # 同時に走らせる解析の数(費用は最大この倍数まで)


MAX_TRACE = 600  # デバッグ用に残す記録の数

class Utterance(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    speaker: Literal["self", "other", "unknown"] = "unknown"
    heard_ms: int | None = Field(default=None, ge=0, le=600_000)  # 聞き取り始めから確定までの長さ(デバッグ用)
    uid: str | None = Field(default=None, max_length=40)  # 同じ発話を指す ID。暫定→確定で、同じ uid の発話を上書きする
    provisional: bool = False  # True なら、まだ話している途中の暫定の文字


class Session:
    """会話と画面の状態。解析(LLM呼び出し)は最大 MAX_INFLIGHT 個まで同時に走らせる。

    - 発話は常に受け取り、検索は中断しない。
    - 走行中に来た発話は、空きができ次第まとめて次の解析に渡す。
    - 結果が逆順に戻ったときは、新しい方を反映し、古い方は捨てる(画面が巻き戻らない)。
    """

    def __init__(self, llm: LLM) -> None:
        self.llm = llm
        self.turns: list[dict] = []
        self.cards: list[dict] = []
        self.topic = ""
        self.note = ""
        self.status = "idle"  # idle | processing | updated | error
        self.error = ""
        self.subscribers: set[asyncio.Queue] = set()
        self.tasks: set[asyncio.Task] = set()
        self.seq = 0  # 受け取った発話の通し番号
        self.started_seq = 0  # ここまでの発話は、いずれかの解析に渡した
        self.applied_seq = 0  # ここまでの発話を含む結果を、画面に反映した
        self.running = 0  # 走行中の解析の数
        self.kick_waiting = False  # 発話のまとめ待ち中
        self.gen = 0  # reset のたびに増やし、古い解析の結果を無視する
        self.moments: list[dict] = []  # 「発話 → その時の検索結果」の組(古い順)
        self.moment_seq = 0  # ここまでの発話は、いずれかの場面に紐づいた
        self.trace: list[dict] = []  # デバッグ用: 発話・解析の時刻の記録
        self.started = time.strftime("%Y%m%d-%H%M%S")
        self.last_save = 0.0
        self.kick_t = 0.0  # 発話をまとめる待ちの開始時刻
        self.checking: list[dict] = []  # 今まさに確認(検索)している語。{"run": 解析ID, "text": 検索語}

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
            "checking": [c["text"] for c in self.checking],
            "llm": self.llm.name,
        }

    def publish(self) -> None:
        data = json.dumps(self.snapshot(), ensure_ascii=False)
        for q in self.subscribers:
            q.put_nowait(data)

    def save(self, label: str = "", name: str | None = None) -> Path:
        """試験の記録(トレース・場面・発話)を、ファイルに書き出す。落ちても、再起動しても、残る。"""
        try:
            rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT, timeout=3).stdout.strip()
        except Exception:
            rev = "?"
        TRACE_DIR.mkdir(parents=True, exist_ok=True)
        path = TRACE_DIR / (name or f"{time.strftime('%Y%m%d-%H%M%S')}-{(label or 'trace')[:30].replace('/', '_').replace(' ', '_')}.json")
        data = {"saved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "label": label, "git": rev, "llm": self.llm.name,
                "trace": self.trace, "moments": self.moments, "turns": self.turns}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        self.last_save = time.time()
        return path

    def _autosave(self) -> None:
        """解析が終わるたびに(5秒以上あけて)書き出す。実験の記録を、うっかり失わないため。"""
        if time.time() - self.last_save >= 5:
            try:
                self.save(name=f"live-{self.started}.json")
            except Exception as e:  # 保存に失敗しても、本来の処理は止めない
                print(f"[sidekick] 自動保存に失敗: {e}", flush=True)

    def _trace(self, ev: dict) -> dict:
        self.trace.append(ev)
        del self.trace[:-MAX_TRACE]
        return ev

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    def add_turn(self, u: Utterance) -> None:
        # 長く間が空いていたら、別の会話とみなして、前の会話の履歴を持ち越さない
        if NEW_CONVERSATION_SEC > 0 and self.turns and time.time() - self.turns[-1]["ts"] > NEW_CONVERSATION_SEC:
            self._clear()
        # 暫定の文字を送られていた発話が確定したり、伸びたりしたときは、同じ発話を上書きする
        prev = next((t for t in reversed(self.turns) if u.uid and t.get("uid") == u.uid), None)
        if prev is not None:
            now = time.time()
            changed = prev["text"] != u.text
            prev.update(text=u.text, ts=now, provisional=u.provisional)
            if not changed:  # 暫定のままだった文字が、そのまま確定しただけ。解析は要らない
                self._trace({"type": "utt", "t": now, "seq": prev["seq"], "speaker": u.speaker, "text": u.text,
                             "heard_ms": u.heard_ms, "provisional": False, "confirm": True})
                self.publish()
                return
            self.seq += 1
            prev["seq"] = self.seq  # 新しい内容として扱う(解析に「新」の印で渡る)
            self._trace({"type": "utt", "t": now, "seq": self.seq, "speaker": u.speaker, "text": u.text,
                         "heard_ms": u.heard_ms, "provisional": u.provisional})
            self.status, self.error = "processing", ""
            self.publish()
            self._kick()
            return
        self.seq += 1
        self._trace({"type": "utt", "t": time.time(), "seq": self.seq, "speaker": u.speaker, "text": u.text,
                     "heard_ms": u.heard_ms, "provisional": u.provisional})
        self.turns.append({"id": uuid.uuid4().hex[:8], "uid": u.uid, "seq": self.seq, "speaker": u.speaker, "text": u.text,
                           "ts": time.time(), "provisional": u.provisional})
        del self.turns[:-MAX_TURNS]
        self.status = "processing"
        self.error = ""
        self.publish()
        self._kick()

    def _kick(self) -> None:
        """未解析の発話があり、空きがあれば、少し待ってから(連続発話をまとめて)解析を始める。"""
        if self.kick_waiting or self.started_seq >= self.seq or self.running >= MAX_INFLIGHT:
            return
        self.kick_waiting = True
        self.kick_t = time.time()
        self._spawn(self._start_after_wait())

    async def _start_after_wait(self) -> None:
        await asyncio.sleep(DEBOUNCE_SEC)
        self.kick_waiting = False
        if self.started_seq >= self.seq or self.running >= MAX_INFLIGHT:
            return
        upto = self.started_seq = self.seq
        self.running += 1
        run_id = uuid.uuid4().hex[:6]
        run = self._trace({"type": "run", "id": run_id, "since": self.applied_seq, "upto": upto, "t_wait": self.kick_t,
                           "t_start": time.time(), "marks": [], "status": "running"})
        self._spawn(self._analyze(run_id, upto, self.gen, list(self.turns), list(self.cards), self.applied_seq, run))

    def _on_progress(self, run_id: str, gen: int, query: str) -> None:
        """LLM が検索を始めたら、その語を画面の「確認中」に出す。"""
        if gen != self.gen or any(c["text"] == query for c in self.checking):
            return
        self.checking.append({"run": run_id, "text": query})
        self.publish()

    async def _analyze(self, run_id: str, upto: int, gen: int, turns: list[dict], cards: list[dict], since: int, run: dict) -> None:
        result, err = None, ""

        def mark(name: str, **kw) -> None:
            run["marks"].append({"t": time.time(), "name": name, **kw})

        try:
            result = await self.llm.analyze(turns, cards, since, lambda q: self._on_progress(run_id, gen, q), mark)
        except asyncio.CancelledError:
            run.update(status="cancelled", t_end=time.time(), outcome="cancelled")
            raise
        except LLMError as e:
            err = str(e)
        except Exception as e:  # 想定外でも入力側を止めない
            err = f"内部エラー: {type(e).__name__}: {e}"
        finally:
            if gen == self.gen:  # reset 後は running が 0 に戻っているので触らない
                self.running -= 1
                self.checking = [c for c in self.checking if c["run"] != run_id]
        run["t_end"] = time.time()
        run["status"] = "error" if err else "ok"
        if result:
            run["usage"], run["model"] = result.usage, result.model
        if gen != self.gen:
            run["outcome"] = "cancelled"
            return  # クリアされた後に戻った結果
        updated = False
        if upto <= self.applied_seq:
            run["outcome"] = "dropped"
            print(f"[sidekick] 古い結果を破棄 (upto={upto} < 反映済み={self.applied_seq})", flush=True)
        elif err:
            run.update(outcome="error", error=err)
            self.error, self.status = err, "error"
        else:
            run["t_applied"] = time.time()
            self.applied_seq = upto
            if result.topic:
                self.topic = result.topic
            if result.update:
                self.cards = [{"id": uuid.uuid4().hex[:8], "image": None, **vars(c)} for c in result.cards]
                self.note = result.note
                self._add_moment(upto)
                updated = True
            run["outcome"] = "applied" if updated else "no_update"
            run["cards"] = len(result.cards)
            self.error = ""
            self.status = "updated" if updated else "idle"
        if self.running > 0 or self.started_seq < self.seq:
            self.status = "processing"  # まだ処理中の解析・未解析の発話がある
        self.publish()
        if updated:
            self._spawn(self._attach_images(list(self.cards), run))
        self._autosave()
        self._kick()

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

    async def _attach_images(self, cards: list[dict], run: dict | None = None) -> None:
        """カード表示後に画像を後付けする(画像待ちで表示を遅らせない)。古いカードは無視。"""
        images = await asyncio.gather(*(og_image(c.get("url")) for c in cards))
        live = {c["id"]: c for c in self.cards}
        changed = False
        for c, img in zip(cards, images):
            if img and c["id"] in live:
                live[c["id"]]["image"] = img
                changed = True
        if run is not None:
            run["t_images"] = time.time()
            run["images"] = sum(1 for img in images if img)
        if changed:
            self.publish()

    def reset(self) -> None:
        self._clear()
        self.publish()

    def _clear(self) -> None:
        """会話の区切り。履歴・カード・処理中の解析をすべて捨てる(発話の通し番号だけは続ける)。"""
        self.gen += 1
        self._trace({"type": "reset", "t": time.time()})
        for t in list(self.tasks):
            t.cancel()
        self.kick_waiting = False
        self.running = 0
        self.checking = []
        self.turns, self.cards, self.moments = [], [], []
        self.started_seq = self.applied_seq = self.moment_seq = self.seq
        self.topic = self.note = self.error = ""
        self.status = "idle"


@asynccontextmanager
async def lifespan(app: FastAPI):
    llm = make_llm()
    print(f"[sidekick] LLM: {llm.name}")
    app.state.session = Session(llm)
    yield
    if app.state.session.trace:  # 止めるときも、記録を残す
        app.state.session.save(name=f"live-{app.state.session.started}.json")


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
    return FileResponse(STATIC / "glance.html")  # 会話中に横目で見る画面


@app.get("/api/trace")
async def get_trace(request: Request) -> dict:
    return {"now": time.time(), "events": request.app.state.session.trace}


class SaveReq(BaseModel):
    label: str = Field(default="", max_length=60)


@app.post("/api/trace/save")
async def save_trace(req: SaveReq, request: Request) -> dict:
    path = request.app.state.session.save(req.label)
    return {"path": str(path.relative_to(ROOT))}


@app.get("/trace")
async def trace_page() -> FileResponse:
    return FileResponse(STATIC / "trace.html")  # 処理の流れを見るデバッグ画面


@app.get("/detail")
async def detail() -> FileResponse:
    return FileResponse(STATIC / "detail.html")  # 詳しい画面(開発・見返し用)


app.mount("/static", StaticFiles(directory=STATIC), name="static")
