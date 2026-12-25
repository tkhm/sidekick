"""グラス利用者の登録と、使用量の上限。実行環境に依存しない(保存先は、SQL を1つ実行する関数として外から渡す)。

- 登録: サービス提供者が作った招待と、グラスに出た短いコードを組み合わせて、1台ずつ登録する
- 上限: 検索、Claude のトークン、音声認識の時間を金額に直し、1人ごとと全体で、月ごとに数える
会話の中身は扱わない。招待と端末のトークンは、ハッシュだけを保存する。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Callable

INVITE_SEC = 3 * 86400
INVITE_TRIES = 5  # コードをこの回数まちがえたら、招待を無効にする
PAIR_SEC = 600
MAX_PAIRS = 200  # 登録待ちの上限(登録の要求だけを大量に送られたときの歯止め)
CODE_CHARS = "23456789BCDFGHJKMNPQRSTVWXZ"  # 見まちがえやすい字と、語ができる母音を除く
CODE_LEN = 8
NEAR = 0.8  # この割合を超えたら、残りが少ないと知らせる
SELF = "self"  # 1人用(GLASS_TOKEN を設定したサーバー)の利用者

# 単価(ドル)。Claude Haiku 5.5(入力が10万トークンまで)、Web 検索、Soniox のリアルタイム認識
USD_SEARCH = 10 / 1000
USD_IN, USD_OUT = 0.10 / 1e6, 0.50 / 1e6
USD_STT_SEC = 0.12 / 3600

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT NOT NULL, limit_usd REAL NOT NULL, stopped INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS invites (hash TEXT PRIMARY KEY, user TEXT NOT NULL, expires REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS pairs (hash TEXT PRIMARY KEY, code TEXT NOT NULL, expires REAL NOT NULL)",
    # key_hash は、1人用で登録に使った GLASS_TOKEN。変えると、登録済みの端末がすべて止まる
    "CREATE TABLE IF NOT EXISTS devices (hash TEXT PRIMARY KEY, id TEXT NOT NULL, user TEXT NOT NULL, created REAL NOT NULL, key_hash TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS usage (user TEXT, month TEXT, searches INTEGER, tokens_in INTEGER, tokens_out INTEGER, stt_sec INTEGER, usd REAL, PRIMARY KEY (user, month))",
)


class AccountError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status, self.code = status, code


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_code(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


class Accounts:
    """`self_key` は GLASS_TOKEN。あれば1人用(招待は使わない)、なければ招待制になる。"""

    def __init__(self, sql: Callable[..., list[dict]], *, self_key: str = "", total_usd: float = 50.0, clock: Callable[[], float] = time.time) -> None:
        self.sql, self.self_key, self.total_usd, self.clock = sql, self_key, total_usd, clock
        for q in SCHEMA:
            sql(q)

    def _month(self) -> str:
        return time.strftime("%Y-%m", time.gmtime(self.clock()))

    def _one(self, query: str, *args) -> dict | None:
        rows = self.sql(query, *args)
        return rows[0] if rows else None

    def _user(self, user: str) -> dict:
        row = self._one("SELECT * FROM users WHERE id = ?", user)
        if row is None:
            raise AccountError(404, "no_user")
        return row

    # ------------------------------------------------------------ 管理
    def add_user(self, name: str, limit_usd: float) -> dict:
        name = name.strip()[:40]
        if not name or not 0 < limit_usd <= 1000:
            raise AccountError(400, "bad_request")
        user = secrets.token_hex(8)
        self.sql("INSERT INTO users (id, name, limit_usd) VALUES (?, ?, ?)", user, name, float(limit_usd))
        return {"id": user, **self.invite(user)}

    def invite(self, user: str) -> dict:
        """1台を登録できる招待を作る。前に作った未使用の招待は無効になる。値を見られるのは、この応答だけ。"""
        self._user(user)
        token = secrets.token_urlsafe(32)
        self.sql("DELETE FROM invites WHERE user = ? OR expires < ?", user, self.clock())
        self.sql("INSERT INTO invites (hash, user, expires) VALUES (?, ?, ?)", _hash(token), user, self.clock() + INVITE_SEC)
        return {"invite": token}

    def update_user(self, user: str, limit_usd: float, stopped: bool) -> dict:
        self._user(user)
        if not 0 < limit_usd <= 1000:
            raise AccountError(400, "bad_request")
        self.sql("UPDATE users SET limit_usd = ?, stopped = ? WHERE id = ?", float(limit_usd), int(stopped), user)
        return {"ok": True}

    def remove_user(self, user: str) -> dict:
        """利用者、招待、端末を消す。全体の上限を正しく保つため、今月の使用量だけは残す。"""
        self._user(user)
        for table in ("devices", "invites"):
            self.sql(f"DELETE FROM {table} WHERE user = ?", user)
        self.sql("DELETE FROM usage WHERE user = ? AND month <> ?", user, self._month())
        self.sql("DELETE FROM users WHERE id = ?", user)
        return {"ok": True}

    def remove_device(self, user: str, device: str) -> dict:
        self.sql("DELETE FROM devices WHERE user = ? AND id = ?", user, device)
        return {"ok": True}

    def overview(self) -> dict:
        month = self._month()
        used = {r["user"]: r for r in self.sql("SELECT * FROM usage WHERE month = ?", month)}
        devices = self.sql("SELECT id, user, created FROM devices ORDER BY created")
        users = [{
            **u, "stopped": bool(u["stopped"]),
            "devices": [{"id": d["id"], "created": d["created"]} for d in devices if d["user"] == u["id"]],
            "usage": {k: used.get(u["id"], {}).get(k, 0) for k in ("searches", "tokens_in", "tokens_out", "stt_sec", "usd")},
        } for u in self.sql("SELECT * FROM users ORDER BY name")]
        return {"month": month, "total_usd": self.total_usd, "used_usd": sum(r["usd"] for r in used.values()), "users": users}

    # ------------------------------------------------------------ 端末の登録
    def start_pair(self) -> dict:
        """端末のトークンと、画面に出すコードを作る。トークンは、コードが登録されるまで使えない。"""
        now = self.clock()
        self.sql("DELETE FROM pairs WHERE expires < ?", now)
        if self._one("SELECT COUNT(*) AS n FROM pairs")["n"] >= MAX_PAIRS:
            raise AccountError(503, "pair_busy")
        code = "".join(secrets.choice(CODE_CHARS) for _ in range(CODE_LEN))
        while self._one("SELECT 1 AS x FROM pairs WHERE code = ?", code):
            code = "".join(secrets.choice(CODE_CHARS) for _ in range(CODE_LEN))
        token = secrets.token_hex(32)
        self.sql("INSERT INTO pairs (hash, code, expires) VALUES (?, ?, ?)", _hash(token), code, now + PAIR_SEC)
        return {"token": token, "code": f"{code[:4]}-{code[4:]}", "expires_in": PAIR_SEC}

    def pair_state(self, token: str) -> dict:
        if self.auth(token):
            return {"state": "ready"}
        waiting = self._one("SELECT 1 AS x FROM pairs WHERE hash = ? AND expires >= ?", _hash(token), self.clock())
        return {"state": "waiting" if waiting else "expired"}

    def join(self, key: str, code: str) -> dict:
        """招待(1人用では GLASS_TOKEN)を持つ人が、グラスに出たコードを入れて、その端末を登録する。"""
        now = self.clock()
        inv = None
        if self.self_key:
            if not hmac.compare_digest(key.encode(), self.self_key.encode()):
                raise AccountError(403, "bad_key")
            user, key_hash = SELF, _hash(self.self_key)
        else:
            inv = self._one("SELECT * FROM invites WHERE hash = ? AND expires >= ? AND tries < ?", _hash(key), now, INVITE_TRIES)
            if inv is None:
                raise AccountError(403, "bad_key")
            user, key_hash = inv["user"], ""
        pair = self._one("SELECT * FROM pairs WHERE code = ? AND expires >= ?", normalize_code(code), now)
        if pair is None:
            if inv:
                self.sql("UPDATE invites SET tries = tries + 1 WHERE hash = ?", inv["hash"])
            raise AccountError(400, "bad_code")
        self.sql("DELETE FROM pairs WHERE hash = ?", pair["hash"])
        if inv:
            self.sql("DELETE FROM invites WHERE hash = ?", inv["hash"])
        self.sql("INSERT INTO devices (hash, id, user, created, key_hash) VALUES (?, ?, ?, ?, ?)", pair["hash"], secrets.token_hex(4), user, now, key_hash)
        return {"ok": True}

    def auth(self, token: str) -> str | None:
        """端末のトークンから利用者を返す。登録されていない、または止められていれば None。"""
        d = self._one("SELECT user, key_hash FROM devices WHERE hash = ?", _hash(token))
        if d is None or d["key_hash"] != (_hash(self.self_key) if self.self_key else ""):
            return None
        if d["user"] == SELF:
            return SELF
        u = self._one("SELECT stopped FROM users WHERE id = ?", d["user"])
        return d["user"] if u and not u["stopped"] else None

    # ------------------------------------------------------------ 使用量
    def quota(self, user: str, reserve_usd: float = 0.0) -> dict:
        """使ってよいか。code は、だめな理由(quota_user / quota_total / stopped)。near は、残りが少ないこと。"""
        month = self._month()
        total = self._one("SELECT COALESCE(SUM(usd), 0) AS usd FROM usage WHERE month = ?", month)["usd"]
        mine = self._one("SELECT usd FROM usage WHERE user = ? AND month = ?", user, month)
        used, limit = (mine["usd"] if mine else 0.0), self.total_usd
        if user != SELF:
            u = self._one("SELECT limit_usd, stopped FROM users WHERE id = ?", user)
            if u is None or u["stopped"]:
                return {"ok": False, "near": False, "code": "stopped"}
            limit = u["limit_usd"]

        def full(spent: float, cap: float) -> bool:
            return spent >= cap or spent + reserve_usd > cap

        code = "quota_user" if user != SELF and full(used, limit) else "quota_total" if full(total, self.total_usd) else ""
        return {"ok": not code, "near": used >= limit * NEAR, "code": code}

    def record(self, user: str, searches: int = 0, tokens_in: int = 0, tokens_out: int = 0, stt_sec: int = 0) -> dict:
        usd = searches * USD_SEARCH + tokens_in * USD_IN + tokens_out * USD_OUT + stt_sec * USD_STT_SEC
        self.sql(
            "INSERT INTO usage (user, month, searches, tokens_in, tokens_out, stt_sec, usd) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (user, month) DO UPDATE SET searches = searches + excluded.searches, tokens_in = tokens_in + excluded.tokens_in, "
            "tokens_out = tokens_out + excluded.tokens_out, stt_sec = stt_sec + excluded.stt_sec, usd = usd + excluded.usd",
            user, self._month(), searches, tokens_in, tokens_out, stt_sec, usd,
        )
        return self.quota(user)

    def reserve_stt(self, user: str, seconds: int) -> dict:
        """音声はサーバーを通らず、実際の長さが分からない。許す長さの分を、先に使ったものとして数える。"""
        q = self.quota(user, seconds * USD_STT_SEC)
        return self.record(user, stt_sec=seconds) | {"ok": True, "code": ""} if q["ok"] else q


# Registry(保存先を持つ側)に、外から頼める操作
OPS = {"add_user", "invite", "update_user", "remove_user", "remove_device", "overview", "start_pair", "pair_state", "join", "auth", "quota", "record", "reserve_stt"}
