"""会話の状態と、解析の流れ(共通ロジック)。

通信(HTTP/SSE)・保存(ディスク)・認証・実行環境(FastAPI / Cloudflare Workers)には、依存しない。
それらは、窓口(コンストラクタの引数)として、外から渡される:
  - publish(json)      : 状態のスナップショットを、画面に配信する(SSE の書き込みなど)
  - fetch_image(url)   : カードの画像(og:image)を取得する
  - metrics            : 中身を含まない指標の出口
  - on_run_done(sess)  : 解析が1回終わるたびに呼ばれる(ローカルの自動保存など)
入口(app.py や、Workers の入口)は、これらをつなぐだけの、薄いアダプタにする。

1回の解析は、判定(triage) → 重複の除去 → 調査(research) → カードの統合。
  - 発話は常に受け取り、検索は中断しない。解析を起こすのは、文字が一定量たまったときだけ。
  - 検索済みの語を覚え、似た語は検索しない(プロンプトのお願いには頼らない)。
  - カードは「足すだけ」。既存カードの文面は書き換えない(画面が落ち着く)。
プライバシー: privacy="strict" では、トレース・指標・ログに、会話の中身(発話・検索語・カード・出典URL)を残さない。
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Awaitable, Callable

from .dedupe import RECENT_SEC, dedupe_queries, merge_cards
from .llm import LLM, LLMError
from .metrics import Metrics, NullMetrics
from .privacy import FULL, STRICT, sanitize_event


@dataclass
class Utterance:
    text: str
    speaker: str = "unknown"  # self | other | unknown
    heard_ms: int | None = None  # 聞き取り始めから確定までの長さ(デバッグ用)
    uid: str | None = None  # 同じ発話を指す ID。暫定→確定で、同じ uid の発話を上書きする
    provisional: bool = False  # True なら、まだ話している途中の暫定の文字


@dataclass
class SessionConfig:
    max_turns: int = 30  # LLMに渡す/保持する直近発話数
    max_moments: int = 30  # 画面に残す過去の場面の数
    max_trace: int = 600  # デバッグ用に残す記録の数
    max_utterance_chars: int = 500  # 1回の発話の上限(超えたら、後ろ側だけを使う)
    debounce_sec: float = 0.5  # 連続発話をまとめる待ち時間
    new_conversation_sec: float = 600.0  # 最後の発話からこの時間が空いたら、新しい会話として始める。0 で無効(手動のみ)
    max_inflight: int = 2  # 同時に走らせる解析の数
    # 解析を起こす条件(秒数ではなく文字数で見る)
    min_new_chars: int = 24  # 新しく溜まった文字がこれ以上
    min_final_chars: int = 6  # 確定した発話なら、短くてもこれ以上(「シタールって何？」は拾い、「そうだね」は拾わない)
    min_gap_sec: float = 4.0  # 解析を始める間隔の下限
    min_update_gap_sec: float = 6.0  # 画面(カード)を更新する間隔の下限
    # 費用の保護(0 で無効)。会話を区切っても、リセットされない
    max_runs_per_min: int = 0
    max_searches_per_hour: int = 0

    @classmethod
    def from_env(cls) -> "SessionConfig":
        e = os.environ.get
        return cls(
            new_conversation_sec=float(e("SIDEKICK_NEW_CONVERSATION_MIN", "10")) * 60,
            min_new_chars=int(e("SIDEKICK_MIN_NEW_CHARS", "24")),
            min_gap_sec=float(e("SIDEKICK_MIN_GAP_SEC", "4")),
            min_update_gap_sec=float(e("SIDEKICK_MIN_UPDATE_GAP_SEC", "6")),
            max_runs_per_min=int(e("SIDEKICK_MAX_RUNS_PER_MIN", "0")),
            max_searches_per_hour=int(e("SIDEKICK_MAX_SEARCHES_PER_HOUR", "0")),
        )


class SessionLimit(Exception):
    """同時に持てるセッション数の上限に達した。"""


async def _no_image(_url: str | None) -> str | None:
    return None


class Session:
    def __init__(
        self,
        llm: LLM,
        *,
        user: str = "local",
        publish: Callable[[str], None] | None = None,
        fetch_image: Callable[[str | None], Awaitable[str | None]] | None = None,
        metrics: Metrics | None = None,
        privacy: str = FULL,
        config: SessionConfig | None = None,
        on_run_done: Callable[["Session"], None] | None = None,
    ) -> None:
        self.llm = llm
        self.user = user  # 仮名ID(指標に付ける)。メールアドレスそのものは、持たない
        self._publish = publish or (lambda _data: None)
        self._fetch_image = fetch_image or _no_image
        self.metrics = metrics or NullMetrics()
        self.privacy = privacy
        self.full = privacy != STRICT  # True のときだけ、トレースに会話の中身を含められる
        self.cfg = config or SessionConfig()
        self.on_run_done = on_run_done
        self.turns: list[dict] = []
        self.cards: list[dict] = []
        self.topic = ""
        self.note = ""
        self.status = "idle"  # idle | processing | updated | error
        self.error = ""
        self.tasks: set[asyncio.Task] = set()
        self.seq = 0  # 受け取った発話の通し番号
        self.started_seq = 0  # ここまでの発話は、いずれかの解析に渡した
        self.applied_seq = 0  # ここまでの発話を含む結果を、画面に反映した
        self.running = 0  # 走行中の解析の数
        self.kick_waiting = False  # 発話のまとめ待ち中
        self.gen = 0  # reset のたびに増やし、古い解析の結果を無視する
        self.moments: list[dict] = []  # 「発話 → その時の検索結果」の組(古い順)
        self.moment_seq = 0  # ここまでの発話は、いずれかの場面に紐づいた
        self.trace: list[dict] = []  # デバッグ用: 発話・解析の時刻の記録(strict では、中身を含まない)
        self.kick_t = 0.0  # 発話をまとめる待ちの開始時刻
        self.searched: list[dict] = []  # この会話で調べた(調べ中の)検索語。{"q","t"}
        self.pending_chars = 0  # 前回の解析以降に、新しく溜まった文字数
        self.final_seen = False  # 確定した発話が、前回の解析以降に届いたか
        self.last_start = 0.0  # 最後に解析を始めた時刻
        self.last_update = 0.0  # 最後にカードを更新した時刻
        self.last_active = time.time()  # 最後に使われた時刻(放置の判定用)
        self.checking: list[dict] = []  # 今まさに確認(検索)している語。{"run": 解析ID, "text": 検索語}
        self._run_times: deque[float] = deque()  # 費用の保護: 解析を始めた時刻
        self._search_times: deque[float] = deque()  # 費用の保護: 検索を始めた時刻

    # ------------------------------------------------------------ 状態の取り出しと配信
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
        self._publish(json.dumps(self.snapshot(), ensure_ascii=False))

    def export(self) -> dict:
        """ローカルの調査用の書き出し(full モードでだけ、ディスクに保存される)。会話の内容を含む。"""
        return {"llm": self.llm.name, "trace": self.trace, "moments": self.moments, "turns": self.turns}

    def _trace(self, ev: dict) -> dict:
        self.trace.append(ev)
        del self.trace[: -self.cfg.max_trace]
        return ev

    def _emit(self, ev: dict) -> None:
        """指標に、中身を含まない形で渡す。失敗しても、本来の処理は止めない。"""
        try:
            clean = sanitize_event(ev)
            if clean:
                self.metrics.record({"user": self.user, **clean})
        except Exception:
            pass

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    def touch(self) -> None:
        self.last_active = time.time()

    # ------------------------------------------------------------ 発話の受け付け
    def _utt_event(self, seq: int, u: Utterance, text: str, now: float, provisional: bool, confirm: bool = False) -> dict:
        ev = {"type": "utt", "t": now, "seq": seq, "speaker": u.speaker, "chars": len(text),
              "heard_ms": u.heard_ms, "provisional": provisional}
        if confirm:
            ev["confirm"] = True
        if self.full:
            ev["text"] = text  # 中身は、full のときだけ
        return ev

    def add_turn(self, u: Utterance) -> None:
        self.touch()
        text = u.text[-self.cfg.max_utterance_chars :]  # 長すぎる文字は、後ろ側だけを使う
        now = time.time()
        # 長く間が空いていたら、別の会話とみなして、前の会話の履歴を持ち越さない
        if self.cfg.new_conversation_sec > 0 and self.turns and now - self.turns[-1]["ts"] > self.cfg.new_conversation_sec:
            self._clear()
        # 暫定の文字を送られていた発話が確定したり、伸びたりしたときは、同じ発話を上書きする
        prev = next((t for t in reversed(self.turns) if u.uid and t.get("uid") == u.uid), None)
        if prev is not None:
            changed = prev["text"] != text
            grown = max(0, len(text) - len(prev["text"]))
            prev.update(text=text, ts=now, provisional=u.provisional)
            if not changed:  # 暫定のままだった文字が、そのまま確定しただけ。解析は要らない
                self._trace(self._utt_event(prev["seq"], u, text, now, False, confirm=True))
                self.publish()
                return
            self.seq += 1
            prev["seq"] = self.seq  # 新しい内容として扱う(解析に「新」の印で渡る)
            ev = self._trace(self._utt_event(self.seq, u, text, now, u.provisional))
            self.pending_chars += grown
        else:
            self.seq += 1
            ev = self._trace(self._utt_event(self.seq, u, text, now, u.provisional))
            self.turns.append({"id": uuid.uuid4().hex[:8], "uid": u.uid, "seq": self.seq, "speaker": u.speaker, "text": text,
                               "ts": now, "provisional": u.provisional})
            del self.turns[: -self.cfg.max_turns]
            self.pending_chars += len(text)
        self.final_seen = self.final_seen or not u.provisional
        if not u.provisional:
            self._emit(ev)  # 確定した発話だけを、指標にする(暫定は、数が多い)
        self.publish()
        self._kick()

    # ------------------------------------------------------------ 解析を起こす条件
    def _runs_limited(self) -> bool:
        if self.cfg.max_runs_per_min <= 0:
            return False
        cutoff = time.time() - 60
        while self._run_times and self._run_times[0] < cutoff:
            self._run_times.popleft()
        return len(self._run_times) >= self.cfg.max_runs_per_min

    def _searches_limited(self, n: int) -> bool:
        if self.cfg.max_searches_per_hour <= 0:
            return False
        cutoff = time.time() - 3600
        while self._search_times and self._search_times[0] < cutoff:
            self._search_times.popleft()
        return len(self._search_times) + n > self.cfg.max_searches_per_hour

    def _worth_running(self) -> bool:
        """解析を起こす価値があるか。文字が一定量たまったとき、または、確定した発話が(短くても)来たとき。"""
        return (
            self.started_seq < self.seq
            and (self.pending_chars >= self.cfg.min_new_chars or (self.final_seen and self.pending_chars >= self.cfg.min_final_chars))
            and not self._runs_limited()
        )

    def _kick(self) -> None:
        """価値があり、空きがあれば、少し待ってから(連続発話をまとめて、間隔も空けて)解析を始める。"""
        if self.kick_waiting or self.running >= self.cfg.max_inflight or not self._worth_running():
            return
        self.kick_waiting = True
        self.kick_t = time.time()
        self._spawn(self._start_after_wait())

    async def _start_after_wait(self) -> None:
        await asyncio.sleep(max(self.cfg.debounce_sec, self.last_start + self.cfg.min_gap_sec - time.time()))
        self.kick_waiting = False
        if not self._worth_running() or self.running >= self.cfg.max_inflight:
            return
        since = self.started_seq  # これより後の発話が、今回の「新」
        upto = self.started_seq = self.seq
        self.pending_chars, self.final_seen, self.last_start = 0, False, time.time()
        self._run_times.append(self.last_start)
        self.running += 1
        self.status, self.error = "processing", ""
        self.publish()
        run_id = uuid.uuid4().hex[:6]
        run = self._trace({"type": "run", "id": run_id, "since": since, "upto": upto, "t_wait": self.kick_t,
                           "t_start": time.time(), "marks": [], "status": "running"})
        self._spawn(self._analyze(run_id, upto, self.gen, list(self.turns), [c["title"] for c in self.cards], since, run))

    def _on_progress(self, run_id: str, gen: int, query: str) -> None:
        """LLM が検索を始めたら、その語を画面の「確認中」に出す(画面にだけ出る。記録はしない)。"""
        if gen != self.gen or any(c["text"] == query for c in self.checking):
            return
        self.checking.append({"run": run_id, "text": query})
        self.publish()

    # ------------------------------------------------------------ 解析 1回
    async def _analyze(self, run_id: str, upto: int, gen: int, turns: list[dict], titles: list[str], since: int, run: dict) -> None:
        full = self.full
        err_code, err_msg, err_detail = "", "", ""
        tri, res, queries, limited = None, None, [], False
        usage = {"in": 0, "out": 0, "searches": 0, "calls": 0}

        def mark(name: str, **kw) -> None:
            rec = {"t": time.time(), "name": name}
            if full and "query" in kw:  # 検索語は、full のときだけ記録する
                rec["query"] = kw["query"]
            run["marks"].append(rec)

        def add_usage(u: dict) -> None:
            for k in usage:
                usage[k] += u.get(k, 0)

        try:
            known = [x["q"] for x in self.searched]
            tri = await self.llm.triage(turns, titles, since, known, mark)
            add_usage(tri.usage)
            now = time.time()
            fresh = " ".join(t["text"] for t in turns if t["seq"] > since)  # 今回、新しく聞こえた発話
            queries, dropped = dedupe_queries(  # 判定中に他の解析が登録した分も弾く
                tri.queries, [x["q"] for x in self.searched],
                [x["q"] for x in self.searched if now - x["t"] <= RECENT_SEC], fresh,
            )
            run["triage"] = {"n_queries": len(tri.queries), "n_duplicates": len(dropped), "has_note": bool(tri.note)}
            if full:
                run["triage"].update(topic=tri.topic, queries=tri.queries, wants=tri.wants, duplicates=dropped, note=tri.note)
            if queries and self._searches_limited(len(queries)):
                queries, limited = [], True  # 費用の保護: 検索の上限に達した
            if queries:
                now = time.time()
                for q in queries:  # 検索の前に登録する(同時に走る別の解析が、同じ語を調べないように)
                    self.searched.append({"q": q, "t": now})
                    self._search_times.append(now)
                    self._on_progress(run_id, gen, q)
                res = await self.llm.research(turns, titles, queries, since, mark, tri.wants)
                add_usage(res.usage)
                run["research"] = {"n_cards": len(res.cards), "searches": res.usage.get("searches", 0)}
                if full:
                    run["research"]["cards"] = [c.title for c in res.cards]
                if not res.cards:  # 何も得られなかった語は「調べ済み」にしない(次の機会に調べ直せる)
                    self.searched = [x for x in self.searched if x["q"] not in queries]
                if res.cards:  # 画面が落ち着くように、更新の間隔を空ける
                    await asyncio.sleep(max(0.0, self.last_update + self.cfg.min_update_gap_sec - time.time()))
        except asyncio.CancelledError:
            run.update(status="cancelled", t_end=time.time(), outcome="cancelled")
            raise
        except LLMError as e:
            err_code, err_msg, err_detail = e.code, str(e), e.detail
        except Exception as e:  # 想定外でも入力側を止めない
            err_code, err_msg, err_detail = "internal", f"内部エラー({type(e).__name__})", str(e)  # 例外の本文は、内容を含みうる
        finally:
            if gen == self.gen:  # reset 後は running が 0 に戻っているので触らない
                self.running -= 1
                self.checking = [c for c in self.checking if c["run"] != run_id]
        run["t_end"] = time.time()
        run["status"] = "error" if err_code else "ok"
        run["usage"], run["model"] = usage, getattr(tri, "model", "")
        if gen != self.gen:
            run["outcome"] = "cancelled"
            return  # クリアされた後に戻った結果
        updated = False
        if err_code:
            for q in queries:  # 調べられなかった語は、次の機会に調べ直せるように、登録を外す
                self.searched = [x for x in self.searched if x["q"] != q]
            run.update(outcome="error", error_code=err_code)
            if full:  # 詳細は、full のときだけ記録する(strict では、種類の記録だけ)
                run["error"], run["error_detail"] = err_msg, err_detail
            self.error, self.status = err_msg, "error"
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
            if tri.error:  # 判定の出力を読めなかった。「調べないと判断した」とは区別して記録する(利用者には見せない)
                run["error_code"] = tri.error
            run["outcome"] = (
                "applied" if updated else "triage_failed" if tri.error else "limited" if limited else "no_search" if not tri.queries
                else "duplicate" if not queries else "no_new_cards"
            )
            self.error, self.status = "", "updated" if updated else "idle"
        if self.running > 0 or self.kick_waiting:
            self.status = "processing"  # ほかの解析が走っている
        self.publish()
        if updated:
            self._spawn(self._attach_images(list(self.cards), run))
        self._emit(run)
        if self.on_run_done:
            try:
                self.on_run_done(self)
            except Exception:  # 保存などの失敗で、本来の処理は止めない
                pass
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
        del self.moments[: -self.cfg.max_moments]
        self.moment_seq = upto

    async def _attach_images(self, cards: list[dict], run: dict | None = None) -> None:
        """カード表示後に画像を後付けする(画像待ちで表示を遅らせない)。古いカードは無視。"""
        images = await asyncio.gather(*(self._fetch_image(c.get("url")) for c in cards))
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

    # ------------------------------------------------------------ 会話の区切り・破棄
    def reset(self) -> None:
        self.touch()
        self._clear()
        self.publish()

    def _clear(self) -> None:
        """会話の区切り。履歴・カード・処理中の解析をすべて捨てる(発話の通し番号と、費用の保護の記録は続ける)。"""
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

    def close(self) -> None:
        """セッションを破棄する(放置された利用者の会話を、メモリから消す)。"""
        self._clear()
        self.trace = []


class SessionManager:
    """利用者ごとに、別々の Session を持つ。放置されたものは、一定時間で破棄する(会話は、メモリにだけ置く)。"""

    def __init__(self, factory: Callable[[str], Session], idle_sec: float = 1800.0, max_sessions: int = 20) -> None:
        self._factory = factory
        self.idle_sec = idle_sec
        self.max_sessions = max_sessions
        self._sessions: dict[str, Session] = {}

    def sweep(self) -> None:
        now = time.time()
        for user in [u for u, s in self._sessions.items() if s.running == 0 and now - s.last_active > self.idle_sec]:
            self._sessions.pop(user).close()

    def get(self, user: str) -> Session:
        self.sweep()
        s = self._sessions.get(user)
        if s is None:
            if len(self._sessions) >= self.max_sessions:
                raise SessionLimit("同時に使える人数の上限に達しました")
            s = self._sessions[user] = self._factory(user)
        s.touch()
        return s

    def sessions(self) -> list[Session]:
        return list(self._sessions.values())
