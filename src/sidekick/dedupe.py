"""検索語の重複判定と、カードの統合(純粋な関数。通信・保存・時刻に依存しない)。

プロンプトのお願いには頼らず、重複と画面の入れ替わりは、ここ(コード)で制御する。
"""

from __future__ import annotations

import re
import uuid

from .llm import Card

SIMILAR_TH = 0.4  # 検索語が「同じ対象」とみなす類似度(文字2-gram の Jaccard)
MAX_CARDS = 3  # 画面に出すカードの数
RECENT_SEC = 45  # この時間内の検索語とは、意味のある語を2つ共有するだけで「同じ対象」とみなす(連発を防ぐ)
# どの検索語にも付きやすく、対象の違いを表さない語。重複の判定では無視する
NOISE_WORDS = ("日本", "2026", "2025", "2027", "おすすめ", "最新", "とは", "について", "情報")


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


_NAME = re.compile(r"[\u30a1-\u30fa\u30fc]{2,}|[A-Za-z]{2,}")


def _fold(s: str) -> str:
    """カタカナをひらがなにそろえ、小文字にする(音声認識の表記ゆれ「ミなも」と「ミナモ」を同じ語として照合する)。"""
    return "".join(chr(ord(c) - 0x60) if "\u30a1" <= c <= "\u30f6" else c for c in s.lower())


def has_heard_new(q: str, seen: list[str], fresh: str) -> bool:
    """検索語に、「いま聞こえたばかりの発話に出てきて、まだ検索していない語」が含まれるか。
    漠然とした検索のあとに、手がかり(店名など)が語られたときの、補足の検索を落とさないため。"""
    if not fresh:
        return False
    known = {_fold(t) for k in seen for t in _tokens(k)}
    text = _fold(fresh)
    # 「効果」「肩こり」のような一般的な語は含めない(同じ話題の連発を抑えるため)。固有名詞らしい語(カタカナ・英字)だけ
    return any(_NAME.search(t) and _fold(t) not in known and _fold(t) in text for t in _tokens(q))


def dedupe_queries(queries: list[str], searched: list[str], recent: list[str] = (), fresh: str = "") -> tuple[list[str], list[str]]:
    """検索済み(調べ中を含む)と似た語、および今回の中で重複した語を弾く。(通す語, 弾いた語) を返す。
    recent(最近の検索語)とは、より厳しく判定する。新しい観点(比較・方法・場所など)は、時間があけば通る。
    ただし fresh(今回新しく聞こえた発話)に出てきた、未検索の語を含む検索語は、重複とみなさない(新しい手がかり)。"""
    keep: list[str] = []
    dropped: list[str] = []
    for q in queries:
        heard_new = has_heard_new(q, [*searched, *keep], fresh)
        if any(similar(q, k) for k in keep) or (
            not heard_new and (any(similar(q, k) for k in searched) or any(similar(q, k, share2=True) for k in recent))
        ):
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
