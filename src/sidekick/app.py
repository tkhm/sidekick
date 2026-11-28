"""FastAPI本体: 発話を受け取り、LLM結果をSSEで画面に流す。単一ユーザー・メモリのみ(永続化しない)。"""

from __future__ import annotations

import asyncio
import json
import os
import re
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
from .llm import LLM, Card, LLMError, make_llm

STATIC = Path(__file__).parent / "static"
ROOT = Path(__file__).resolve().parents[2]
TRACE_DIR = ROOT / "experiments" / "traces"  # 会話の文字を含むので、Git の管理外(.gitignore)
MAX_TURNS = 30  # LLMに渡す/保持する直近発話数
MAX_MOMENTS = 30  # 画面に残す過去の場面の数
DEBOUNCE_SEC = 0.5  # 連続発話をまとめる待ち時間
# 最後の発話からこの時間が空いたら、次の発話で新しい会話として始める(履歴を持ち越さない)。0 で無効(手動のみ)
NEW_CONVERSATION_SEC = float(os.environ.get("SIDEKICK_NEW_CONVERSATION_MIN", "10")) * 60
MAX_INFLIGHT = 2  # 同時に走らせる解析の数
# 解析を起こす条件(秒数ではなく文字数で見る。2.5秒ごとの暫定の文字を毎回解析すると、費用が膨らみ画面が落ち着かない)
MIN_NEW_CHARS = int(os.environ.get("SIDEKICK_MIN_NEW_CHARS", "24"))  # 新しく溜まった文字がこれ以上
MIN_FINAL_CHARS = 6  # 確定した発話なら、短くてもこれ以上(「シタールって何？」は拾い、「そうだね」は拾わない)
MIN_GAP_SEC = float(os.environ.get("SIDEKICK_MIN_GAP_SEC", "4"))  # 解析を始める間隔の下限
SIMILAR_TH = 0.4  # 検索語が「同じ対象」とみなす類似度(文字2-gram の Jaccard)
MAX_CARDS = 3  # 画面に出すカードの数
RECENT_SEC = 45  # この時間内の検索語とは、意味のある語を2つ共有するだけで「同じ対象」とみなす(連発を防ぐ)
MIN_UPDATE_GAP_SEC = float(os.environ.get("SIDEKICK_MIN_UPDATE_GAP_SEC", "6"))  # 画面(カード)を更新する間隔の下限
# どの検索語にも付きやすく、対象の違いを表さない語。重複の判定では無視する
NOISE_WORDS = ("日本", "2026", "2025", "2027", "おすすめ", "最新", "とは", "について", "情報")

MAX_TRACE = 600  # デバッグ用に残す記録の数

class Utterance(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    speaker: Literal["self", "other", "unknown"] = "unknown"
    heard_ms: int | None = Field(default=None, ge=0, le=600_000)  # 聞き取り始めから確定までの長さ(デバッグ用)
    uid: str | None = Field(default=None, max_length=40)  # 同じ発話を指す ID。暫定→確定で、同じ uid の発話を上書きする
    provisional: bool = False  # True なら、まだ話している途中の暫定の文字


def _norm(q: str) -> str:
    return re.sub(r"[\s\u3000、。・,.\-]+", "", q.lower())


def _bigrams(s: str) -> set[str]:
    return {s[i : i + 2] for i in range(len(s) - 1)} or {s}


def _tokens(q: str) -> set[str]:
    """検索語を、意味のある語の集合にする(空白区切り。余分な語を除く)。"""
    for w in NOISE_WORDS:
        q = q.replace(w, " ")
    return {t for t in re.split(r"[\s\u3000、。・,.\-]+", q.lower()) if len(t) >= 2}


def similar(a: str, b: str, th: float = SIMILAR_TH, share2: bool = False) -> bool:
    """2つの検索語が、同じ対象を指しているとみなせるか。
    余分な語を除いたうえで、一方が他方を含む、または文字2-gramが似ている。
    share2=True なら、意味のある語を2つ以上共有しているだけでも「同じ」とする(短い時間内の連発を防ぐための、厳しめの判定)。"""
    ta, tb = _tokens(a), _tokens(b)
    if share2 and len(ta & tb) >= 2:
        return True
    if not share2 and len(ta - tb) >= 2:  # 調べ済みの語に無い、意味のある語が2つ以上増えている = 新しい観点(例: 「横浜」「店舗」)
        return False
    na, nb = _norm("".join(ta)), _norm("".join(tb))
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    A, B = _bigrams(na), _bigrams(nb)
    return len(A & B) / len(A | B) >= th


def dedupe_queries(queries: list[str], searched: list[str], recent: list[str] = ()) -> tuple[list[str], list[str]]:
    """検索済み(調べ中を含む)と似た語、および今回の中で重複した語を弾く。(通す語, 弾いた語) を返す。
    recent(最近の検索語)とは、より厳しく判定する。新しい観点(比較・方法・場所など)は、時間があけば通る。"""
    keep: list[str] = []
    dropped: list[str] = []
    for q in queries:
        if any(similar(q, k) for k in [*searched, *keep]) or any(similar(q, k, share2=True) for k in recent):
            dropped.append(q)
        else:
            keep.append(q)
    return keep, dropped


def merge_cards(existing: list[dict], new: list[Card]) -> tuple[list[dict], bool]:
    """新しいカードを先頭に足す。既存のカードは、文面を書き換えずに残す(画面が落ち着くように)。(結果, 変化したか)。"""
    out = list(existing)
    added = False
    for c in reversed(new):
        if any((c.url and e.get("url") == c.url) or _norm(c.title) == _norm(e["title"]) for e in out):
            continue
        out.insert(0, {"id": uuid.uuid4().hex[:8], "image": None, **vars(c)})
        added = True
    return out[:MAX_CARDS], added


class Session:
    """会話と画面の状態。1回の解析は、判定(triage) → 重複の除去 → 調査(research) → カードの統合。

    - 発話は常に受け取り、検索は中断しない。解析を起こすのは、文字が一定量たまったときだけ。
    - 検索済みの語を覚え、似た語は検索しない(プロンプトのお願いには頼らない)。
    - カードは「足すだけ」。既存カードの文面は書き換えない(画面が落ち着く)。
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
        self.searched: list[dict] = []  # この会話で調べた(調べ中の)検索語。{"q","t"}
        self.pending_chars = 0  # 前回の解析以降に、新しく溜まった文字数
        self.final_seen = False  # 確定した発話が、前回の解析以降に届いたか
        self.last_start = 0.0  # 最後に解析を始めた時刻
        self.last_update = 0.0  # 最後にカードを更新した時刻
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
            grown = max(0, len(u.text) - len(prev["text"]))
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
            self.pending_chars += grown
            self.final_seen = self.final_seen or not u.provisional
            self.publish()
            self._kick()
            return
        self.seq += 1
        self._trace({"type": "utt", "t": time.time(), "seq": self.seq, "speaker": u.speaker, "text": u.text,
                     "heard_ms": u.heard_ms, "provisional": u.provisional})
        self.turns.append({"id": uuid.uuid4().hex[:8], "uid": u.uid, "seq": self.seq, "speaker": u.speaker, "text": u.text,
                           "ts": time.time(), "provisional": u.provisional})
        del self.turns[:-MAX_TURNS]
        self.pending_chars += len(u.text)
        self.final_seen = self.final_seen or not u.provisional
        self.publish()
        self._kick()

    def _worth_running(self) -> bool:
        """解析を起こす価値があるか。文字が一定量たまったとき、または、確定した発話が(短くても)来たとき。"""
        return self.started_seq < self.seq and (
            self.pending_chars >= MIN_NEW_CHARS or (self.final_seen and self.pending_chars >= MIN_FINAL_CHARS)
        )

    def _kick(self) -> None:
        """価値があり、空きがあれば、少し待ってから(連続発話をまとめて、間隔も空けて)解析を始める。"""
        if self.kick_waiting or self.running >= MAX_INFLIGHT or not self._worth_running():
            return
        self.kick_waiting = True
        self.kick_t = time.time()
        self._spawn(self._start_after_wait())

    async def _start_after_wait(self) -> None:
        await asyncio.sleep(max(DEBOUNCE_SEC, self.last_start + MIN_GAP_SEC - time.time()))
        self.kick_waiting = False
        if not self._worth_running() or self.running >= MAX_INFLIGHT:
            return
        since = self.started_seq  # これより後の発話が、今回の「新」
        upto = self.started_seq = self.seq
        self.pending_chars, self.final_seen, self.last_start = 0, False, time.time()
        self.running += 1
        self.status, self.error = "processing", ""
        self.publish()
        run_id = uuid.uuid4().hex[:6]
        run = self._trace({"type": "run", "id": run_id, "since": since, "upto": upto, "t_wait": self.kick_t,
                           "t_start": time.time(), "marks": [], "status": "running"})
        self._spawn(self._analyze(run_id, upto, self.gen, list(self.turns), [c["title"] for c in self.cards], since, run))

    def _on_progress(self, run_id: str, gen: int, query: str) -> None:
        """LLM が検索を始めたら、その語を画面の「確認中」に出す。"""
        if gen != self.gen or any(c["text"] == query for c in self.checking):
            return
        self.checking.append({"run": run_id, "text": query})
        self.publish()

    async def _analyze(self, run_id: str, upto: int, gen: int, turns: list[dict], titles: list[str], since: int, run: dict) -> None:
        err, tri, res, queries = "", None, None, []
        usage = {"in": 0, "out": 0, "searches": 0, "calls": 0}

        def mark(name: str, **kw) -> None:
            run["marks"].append({"t": time.time(), "name": name, **kw})

        def add_usage(u: dict) -> None:
            for k in usage:
                usage[k] += u.get(k, 0)

        try:
            known = [x["q"] for x in self.searched]
            tri = await self.llm.triage(turns, titles, since, known, mark)
            add_usage(tri.usage)
            now = time.time()
            queries, dropped = dedupe_queries(  # 判定中に他の解析が登録した分も弾く
                tri.queries, [x["q"] for x in self.searched],
                [x["q"] for x in self.searched if now - x["t"] <= RECENT_SEC],
            )
            run["triage"] = {"topic": tri.topic, "queries": tri.queries, "wants": tri.wants, "duplicates": dropped, "note": tri.note}
            if queries:
                now = time.time()
                for q in queries:  # 検索の前に登録する(同時に走る別の解析が、同じ語を調べないように)
                    self.searched.append({"q": q, "t": now})
                    self._on_progress(run_id, gen, q)
                res = await self.llm.research(turns, titles, queries, since, mark, tri.wants)
                add_usage(res.usage)
                run["research"] = {"cards": [c.title for c in res.cards], "searches": res.usage.get("searches", 0)}
                if not res.cards:  # 何も得られなかった語は「調べ済み」にしない(次の機会に調べ直せる。失敗した語が、後の検索を重複として弾いた)
                    self.searched = [x for x in self.searched if x["q"] not in queries]
                if res.cards:  # 画面が落ち着くように、更新の間隔を空ける
                    await asyncio.sleep(max(0.0, self.last_update + MIN_UPDATE_GAP_SEC - time.time()))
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
        run["usage"], run["model"] = usage, getattr(tri, "model", "")
        if gen != self.gen:
            run["outcome"] = "cancelled"
            return  # クリアされた後に戻った結果
        updated = False
        if err:
            for q in queries:  # 調べられなかった語は、次の機会に調べ直せるように、登録を外す
                self.searched = [x for x in self.searched if x["q"] != q]
            run.update(outcome="error", error=err)
            self.error, self.status = err, "error"
        else:
            self.applied_seq = max(self.applied_seq, upto)
            if tri.topic:
                self.topic = tri.topic
            if res and res.cards:
                merged, changed = merge_cards(self.cards, res.cards)
                if changed:  # 新しい情報があったときだけ、画面を変える
                    self.last_update = time.time()
                    self.cards, self.note = merged, tri.note
                    self._add_moment(upto)
                    updated = True
                    run["t_applied"], run["cards"] = time.time(), len(res.cards)
            run["outcome"] = "applied" if updated else ("no_search" if not tri.queries else "duplicate" if not queries else "no_new_cards")
            self.error, self.status = "", "updated" if updated else "idle"
        if self.running > 0 or self.kick_waiting:
            self.status = "processing"  # ほかの解析が走っている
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
        self.searched, self.pending_chars, self.final_seen, self.last_start, self.last_update = [], 0, False, 0.0, 0.0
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
