"""プライバシーのモードと、「中身を含まない記録」の許可リスト。

- full  : ローカルで、自分の会話を調べるためのモード。トレースに、発話・検索語・カードの文字を含められる。
- strict: ホスト用。会話の中身(発話・検索語・カード・出典URL)を、記録・保存・ログに、一切残さない。数字と種類だけを残す。

`sanitize_event` は、許可リスト方式: 知っている項目だけを、型を確かめて、通す。未知の項目は、すべて捨てる
(新しい項目を足したときに、うっかり中身が漏れないように)。
"""

from __future__ import annotations

import hashlib
import os

FULL = "full"
STRICT = "strict"

SPEAKERS = {"self", "other", "unknown"}
STATUSES = {"running", "ok", "error", "cancelled"}
OUTCOMES = {"applied", "triage_failed", "no_search", "duplicate", "no_new_cards", "limited", "error", "cancelled"}
ERROR_CODES = {"auth", "rate_limit", "network", "api", "refusal", "max_tokens", "parse", "internal", "limit"}
MARK_NAMES = {"triage_end", "first_byte", "search_begin", "search_query", "search_result", "answer_start", "end"}
USAGE_KEYS = ("in", "out", "searches", "calls")


def mode_from_env() -> str:
    return STRICT if os.environ.get("SIDEKICK_PRIVACY", FULL).lower() == STRICT else FULL


def pseudo_id(user: str, salt: str = "") -> str:
    """利用者の仮名ID。メールなどから、元に戻せない短い文字列を作る(塩つきのハッシュ)。"""
    return hashlib.sha256((salt + user.strip().lower()).encode()).hexdigest()[:12]


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _int(v) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _enum(v, allowed: set[str]) -> str | None:
    return v if isinstance(v, str) and v in allowed else (None if v is None else "other")


def _put(out: dict, key: str, val) -> None:
    if val is not None:
        out[key] = val


def sanitize_event(ev: dict) -> dict:
    """トレースの1件から、数字・真偽値・決まった種類の値だけを取り出す(文字列の中身は、すべて捨てる)。"""
    out: dict = {}
    kind = ev.get("type")
    if kind not in ("utt", "run", "reset"):
        return out
    out["type"] = kind
    _put(out, "t", _num(ev.get("t")))
    if kind == "utt":
        _put(out, "seq", _int(ev.get("seq")))
        _put(out, "speaker", _enum(ev.get("speaker"), SPEAKERS))
        _put(out, "chars", _int(ev.get("chars")))
        _put(out, "heard_ms", _int(ev.get("heard_ms")))
        for k in ("provisional", "confirm"):
            if isinstance(ev.get(k), bool):
                out[k] = ev[k]
    elif kind == "run":
        _put(out, "id", ev.get("id") if isinstance(ev.get("id"), str) and len(ev["id"]) <= 12 else None)
        for k in ("since", "upto", "cards", "images"):
            _put(out, k, _int(ev.get(k)))
        for k in ("t_wait", "t_start", "t_end", "t_applied", "t_images"):
            _put(out, k, _num(ev.get(k)))
        _put(out, "status", _enum(ev.get("status"), STATUSES))
        _put(out, "outcome", _enum(ev.get("outcome"), OUTCOMES))
        _put(out, "error_code", _enum(ev.get("error_code"), ERROR_CODES))
        model = ev.get("model")
        if isinstance(model, str) and len(model) <= 40 and all(c.isalnum() or c in "-._:" for c in model):
            out["model"] = model
        usage = ev.get("usage")
        if isinstance(usage, dict):
            out["usage"] = {k: _int(usage.get(k)) or 0 for k in USAGE_KEYS}
        out["marks"] = [
            {"t": _num(m.get("t")), "name": _enum(m.get("name"), MARK_NAMES)}
            for m in (ev.get("marks") or []) if isinstance(m, dict)
        ]
        for k, keys in (("triage", ("n_queries", "n_duplicates")), ("research", ("n_cards", "searches"))):
            src = ev.get(k)
            if isinstance(src, dict):
                out[k] = {kk: _int(src.get(kk)) or 0 for kk in keys}
                if k == "triage":
                    out[k]["has_note"] = bool(src.get("has_note"))
    return out
