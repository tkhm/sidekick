"""登録と使用量の上限の検査(費用なし)。実行: uv run python tests/test_accounts.py"""
import asyncio
import sqlite3

from sidekick.accounts import INVITE_SEC, INVITE_TRIES, MAX_PAIRS, PAIR_SEC, SELF, AccountError, Accounts
from sidekick.llm import Analysis, LLMError, Triage
from sidekick.metering import MeteredLLM


class Clock:
    t = 1_798_000_000.0  # 2026-12-23

    def __call__(self):
        return self.t


def new(**kw):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    clock = Clock()
    a = Accounts(lambda q, *args: [dict(r) for r in db.execute(q, args)], clock=clock, **kw)
    return a, clock, db


def fails(code, fn, *a):
    try:
        fn(*a)
    except AccountError as e:
        assert e.code == code, e.code
        return
    raise AssertionError(f"{code} にならない")


def test_invite_registers_one_device():
    a, clock, db = new()
    u = a.add_user("A", 10)
    p = a.start_pair()
    assert a.auth(p["token"]) is None and a.pair_state(p["token"]) == {"state": "waiting"}
    a.join(u["invite"], f" {p['code'].lower()} ")
    assert a.auth(p["token"]) == u["id"] and a.pair_state(p["token"]) == {"state": "ready"}
    q = a.start_pair()
    fails("bad_key", a.join, u["invite"], q["code"])  # 1つの招待で1台
    a.join(a.invite(u["id"])["invite"], q["code"])
    assert a.auth(q["token"]) == u["id"] and len(a.overview()["users"][0]["devices"]) == 2
    dump = "\n".join(db.iterdump())
    assert not any(secret in dump for secret in (p["token"], q["token"], u["invite"]))  # 保存するのはハッシュだけ
    a.update_user(u["id"], 10, True)
    assert a.auth(p["token"]) is None and a.quota(u["id"])["code"] == "stopped"
    a.update_user(u["id"], 10, False)
    assert a.auth(p["token"]) == u["id"]
    a.remove_user(u["id"])
    assert a.auth(p["token"]) is None and a.auth(q["token"]) is None


def test_expiry_and_guessing():
    a, clock, _ = new()
    u = a.add_user("A", 10)
    p = a.start_pair()
    for _ in range(INVITE_TRIES):
        fails("bad_code", a.join, u["invite"], "AAAA-AAAA")
    fails("bad_key", a.join, u["invite"], p["code"])  # まちがえすぎた招待は、正しいコードでも使えない
    invite = a.invite(u["id"])["invite"]
    clock.t += PAIR_SEC + 1
    assert a.pair_state(p["token"]) == {"state": "expired"}
    fails("bad_code", a.join, invite, p["code"])
    clock.t += INVITE_SEC
    fails("bad_key", a.join, invite, a.start_pair()["code"])
    for _ in range(MAX_PAIRS - 1):
        a.start_pair()
    fails("pair_busy", a.start_pair)
    clock.t += PAIR_SEC + 1
    a.start_pair()  # 期限が切れれば、また登録できる


def test_limits_per_user_and_total():
    a, clock, _ = new(total_usd=0.05)
    u, v = a.add_user("A", 0.03)["id"], a.add_user("B", 1)["id"]
    assert a.record(u, searches=2)["near"] is False
    assert a.record(u, tokens_in=50_000)["near"] is True  # 0.025 ドル。8割を超えた
    assert a.reserve_stt(u, 600)["code"] == "quota_user"  # 残りより多い分は、先に断る
    assert a.quota(u)["ok"] and not a.record(u, searches=1)["ok"]
    assert a.quota(v)["ok"] and a.record(v, searches=2)["code"] == "quota_total"
    a.remove_user(v)
    assert round(a.overview()["used_usd"], 4) == 0.055  # 利用者を消しても、全体の合計は減らない
    clock.t += 31 * 86400
    assert a.quota(u) == {"ok": True, "near": False, "code": ""}  # 月が変わると戻る


def test_self_host():
    a, _, db = new(self_key="k" * 24, total_usd=0.05)
    p = a.start_pair()
    fails("bad_key", a.join, "x", p["code"])
    fails("bad_key", a.join, "あ", p["code"])
    a.join("k" * 24, p["code"])
    assert a.auth(p["token"]) == SELF
    assert a.record(SELF, searches=5)["code"] == "quota_total"
    sql = a.sql
    assert Accounts(sql, self_key="z" * 24).auth(p["token"]) is None  # GLASS_TOKEN を変えると、全部の端末が止まる
    assert Accounts(sql).auth(p["token"]) is None  # 招待制に切り替えても、使えない


def test_metering():
    async def go():
        a, *_ = new()
        u = a.add_user("A", 0.05)["id"]

        class Fake:
            name = "fake"
            fail = None

            async def triage(self, *_):
                return Triage(usage={"in": 1000, "out": 100, "searches": 0, "calls": 1})

            async def research(self, *_):
                if self.fail:
                    raise self.fail
                return Analysis(usage={"in": 20_000, "out": 500, "searches": 2, "calls": 1})

        async def quota():
            return a.quota(u)

        async def record(**used):
            a.record(u, **used)
        fake = Fake()
        m = MeteredLLM(fake, quota, record)
        used = lambda: {k: v for k, v in a.overview()["users"][0]["usage"].items() if k != "usd"}  # noqa: E731
        await m.triage([], [], 0, [])
        await m.research([], [], ["q1", "q2"])
        assert used() == {"searches": 2, "tokens_in": 21_000, "tokens_out": 600, "stt_sec": 0}
        for fake.fail in (LLMError("api", "x"), asyncio.CancelledError()):  # 途中で終わった検索も数える
            try:
                await m.research([], [], ["q1"])
            except (LLMError, asyncio.CancelledError):
                pass
        assert used()["searches"] == 4
        a.record(u, searches=1)
        for call in (m.triage([], [], 0, []), m.research([], [], ["q"])):
            try:
                await call
                raise AssertionError("上限を超えて使えた")
            except LLMError as e:
                assert e.code == "limit"
        assert used()["searches"] == 5
    asyncio.run(go())


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
