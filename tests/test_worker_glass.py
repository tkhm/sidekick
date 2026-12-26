"""Worker の入口の経路の検査(費用なし)。Workers の実行環境を偽物に置き換え、entry.py をそのまま動かす。

確かめるのは、トークンで入れるのがグラス用のパスだけで、ほかは Access で拒否されたままであること。実行環境そのものの動作は、pywrangler dev で確かめる。
実行: uv run python tests/test_worker_glass.py
"""
import asyncio
import json
import sqlite3
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS

TOKEN = "test-token-0123456789abcdef"
sent_to_provider = []


class Headers(dict):
    def get(self, k, d=None):
        return next((v for kk, v in self.items() if kk.lower() == k.lower()), d)


class Req:
    def __init__(self, url, init=None):
        init = init or {}
        self.url, self.method, self.headers, self.body = url, init.get("method", "GET"), Headers(init.get("headers", {})), init.get("body")

    @classmethod
    def new(cls, url, init):
        return cls(url, init)

    async def text(self):
        return self.body or ""


class Resp:
    def __init__(self, body=None, status=200, headers=None):
        self.body, self.status, self.headers = body, status, Headers(headers or {})

    async def text(self):
        return self.body


class Writer:
    def __init__(self):
        self.out, self.closed = [], False

    async def write(self, data):
        self.out.append(data)

    async def close(self):
        self.closed = True


class Stream:
    @classmethod
    def new(cls):
        w = Writer()
        return NS(writable=NS(getWriter=lambda: w), readable=w)


async def provider_fetch(url, init=None):
    if "soniox" in url:  # カードの画像を取りに行く分は、数えない
        sent_to_provider.append((url, init))

    async def text():
        return json.dumps({"api_key": "snx_temp_x", "expires_at": "z"})
    return NS(status=201, ok=True, text=text)


class Base:
    def __init__(self, ctx, env):
        self.ctx, self.env = ctx, env


def module(name, **kw):
    m = ModuleType(name)
    m.__dict__.update(kw)
    sys.modules[name] = m


module("js", Object=NS(fromEntries=None), Request=Req, TextEncoder=NS(new=lambda: NS(encode=lambda t: t)), TransformStream=Stream, URL=None,
       AbortSignal=NS(timeout=lambda ms: None), fetch=provider_fetch)
module("pyodide")
module("pyodide.ffi", to_js=lambda o, dict_converter=None: o)
module("workers", DurableObject=Base, WorkerEntrypoint=Base, Response=Resp)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker" / "src"))
import entry  # noqa: E402

from sidekick.llm import MockLLM  # noqa: E402

entry.AnthropicLLM = lambda *a, **k: MockLLM()


def sql_ctx():
    """DO のストレージの SQL を、sqlite3 で代わりにする。"""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row

    def run(query, *args):
        rows = [dict(r) for r in db.execute(query, args)]
        return NS(toArray=lambda: rows)
    return NS(storage=NS(sql=NS(exec=run)))


class Env(NS):
    def __init__(self, **kw):
        super().__init__(**{"ACCESS_AUD": "aud", "ACCESS_TEAM_DOMAIN": "team", "ANTHROPIC_API_KEY": "real-llm", "SONIOX_API_KEY": "real-stt",
                            "GLASS_TOKEN": TOKEN, "GLASS_USER": "Me@example.com", "METRICS_SALT": "salt", **kw})
        self.objects = {}

        async def asset(url):
            return Resp("asset")
        self.ASSETS = NS(fetch=asset)
        reg = entry.Registry(sql_ctx(), self)
        self.accounts = reg.accounts
        self.REGISTRY = NS(getByName=lambda n: reg)
        self.USER_SESSION = NS(getByName=lambda n: self.objects.setdefault(n, entry.UserSession(None, self)))


def invite_env(**kw):
    return Env(GLASS_TOKEN=None, GLASS_INVITE="1", GLASS_USER="", ADMIN_EMAIL="Admin@example.com", **kw)


async def call(env, method, path, body=None, token=TOKEN, headers=None):
    headers = {**({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})}
    return await entry.Default(None, env).fetch(Req(f"https://x{path}", {"method": method, "headers": headers, "body": None if body is None else json.dumps(body)}))


def test_token_opens_only_glass_paths():
    async def go():
        env = Env()
        for path in ("/", "/detail", "/trace", "/static/app.js", "/api/events", "/api/trace", "/glass", "/glass/", "/glassy", "/glass/apix",
                     "/admin", "/admin/admin.js", "/admin/api/overview", "/admin.html", "/glass/check/../../admin.html", "/glass/check/x.html"):
            assert (await call(env, "GET", path)).status == 403, path
        assert (await call(env, "POST", "/api/utterance", {"text": "x"})).status == 403
        assert (await call(env, "POST", "/glass/api/reset", token=None)).status == 401
        assert (await call(env, "POST", "/glass/api/reset", token="wrong")).status == 401
        for path in ("/glass/api/trace", "/glass/api/../../api/trace", "/glass/api/events/x"):
            assert (await call(env, "GET", path)).status == 404, path
        r = await call(env, "OPTIONS", "/glass/api/utterance", token=None)
        assert r.status == 204 and r.headers["access-control-allow-origin"] == "*"
        assert not env.objects  # 拒否した要求では、DO を起こさない
        for method, path in (("POST", "/glass/api/reset"), ("POST", "/glass/api/pair"), ("GET", "/glass/join"), ("POST", "/glass/join"), ("GET", "/glass/check/")):
            assert (await call(Env(GLASS_TOKEN=None), method, path)).status == 403, path  # 設定がなければ、いままでどおり
        assert (await call(Env(KILL_SWITCH="1"), "POST", "/glass/api/reset")).status == 503
    asyncio.run(go())


def test_session_is_shared_with_web_and_view_is_slim():
    async def go():
        env = Env()
        r = await call(env, "GET", "/glass/api/events")
        assert r.status == 200 and r.headers["content-type"] == "text/event-stream" and r.headers["access-control-allow-origin"] == "*"
        assert list(env.objects) == [entry.pseudo_id("me@example.com", "salt")]  # Web 版が Access のメールから作る ID と同じ
        do = next(iter(env.objects.values()))
        web = (await do.fetch(Req(f"https://do/api/events?u={next(iter(env.objects))}"))).body
        assert (await call(env, "POST", "/glass/api/utterance", {"text": "昨日スタールに行ってきたんだよ", "uid": "g1"})).status == 200
        assert (await call(env, "POST", "/glass/api/utterance", {"text": ""})).status == 400
        for _ in range(60):
            await asyncio.sleep(0.1)
            if do.session.cards:
                break
        await asyncio.sleep(0.05)
        glass = [json.loads(x[6:]) for x in r.body.out]
        assert glass[-1]["cards"][0]["title"] == "スタール(カレー店)" and glass[-1]["cards"][0]["url"] and "image" not in glass[-1]["cards"][0] and "turns" not in glass[-1]
        assert all(a != b for a, b in zip(glass, glass[1:]))  # 同じ表示は、送り直さない
        assert len(web.out) > len(glass) and json.loads(web.out[-1][6:])["turns"][0]["uid"] == "glass:g1"  # Web 版には、全体が届く
        do.writers.clear(), do.glass_writers.clear()
    asyncio.run(go())


def test_stt_key_can_only_be_shortened():
    seconds = lambda **kw: entry.stt_key_sec(NS(**kw))
    assert [seconds(), seconds(STT_KEY_SEC="60"), seconds(STT_KEY_SEC="9999")] == [600, 60, 600]


def test_stt_key_limit():
    async def go():
        env = Env(MAX_STT_KEYS_PER_HOUR="1")
        r = await call(env, "POST", "/glass/api/stt-key", {"provider": "soniox"})
        assert r.status == 200 and json.loads(r.body)["api_key"] == "snx_temp_x" and "real-stt" not in r.body
        assert sent_to_provider[0][1]["headers"]["Authorization"] == "Bearer real-stt"
        r = await call(env, "POST", "/glass/api/stt-key", {"provider": "soniox"})
        assert r.status == 429 and json.loads(r.body)["error"] == "stt_key_limit" and len(sent_to_provider) == 1
    asyncio.run(go())


async def admin(env, op, body=None, user="admin@example.com", ctype="application/json"):
    """Access でログインした人として、管理画面の操作をする。JWT の検証そのものは test_access.py で確かめる。"""
    real = entry.authenticate

    async def fake(request, env):
        return entry.pseudo_id(user, "salt")
    entry.authenticate = fake
    try:
        r = await call(env, "POST", f"/admin/api/{op}", body or {}, token=None, headers={"content-type": ctype})
    finally:
        entry.authenticate = real
    return r.status, json.loads(r.body) if r.status in (200, 400, 404) and r.body.startswith("{") else r.body


async def register(env, key):
    """端末でコードを出し、登録ページで入れる。端末のトークンを返す。"""
    p = json.loads((await call(env, "POST", "/glass/api/pair", token=None)).body)
    assert json.loads((await call(env, "GET", "/glass/api/pair", token=p["token"])).body) == {"state": "waiting"}
    assert (await call(env, "POST", "/glass/api/reset", token=p["token"])).status == 401  # 登録が済むまで使えない
    r = await call(env, "POST", "/glass/join", {"key": key, "code": p["code"].lower()}, token=None)
    assert r.status == 200 and "access-control-allow-origin" not in r.headers, r.body
    assert json.loads((await call(env, "GET", "/glass/api/pair", token=p["token"])).body) == {"state": "ready"}
    return p["token"]


def test_invited_users_are_separated_and_removable():
    async def go():
        env = invite_env()
        assert (await call(env, "POST", "/glass/api/reset")).status == 401
        assert (await admin(env, "overview", user="other@example.com"))[0] == 403  # Access を通っても、管理者以外は入れない
        assert (await admin(env, "overview", ctype="text/plain"))[0] == 404
        assert (await admin(env, "record", {"user": "x"}))[0] == 404  # 使用量は、画面からは書けない
        assert (await admin(env, "add_user", {"name": "A", "limit_usd": "x"}))[0] == 400
        a = (await admin(env, "add_user", {"name": "A", "limit_usd": 10}))[1]
        b = (await admin(env, "add_user", {"name": "B", "limit_usd": 10}))[1]
        ta, tb = await register(env, a["invite"]), await register(env, b["invite"])
        stream = (await call(env, "GET", "/glass/api/events", token=ta)).body
        assert (await call(env, "POST", "/glass/api/reset", token=tb)).status == 200
        assert len(env.objects) == 2  # 会話は、利用者ごとに分かれる
        users = (await admin(env, "overview"))[1]["users"]
        assert [(u["name"], len(u["devices"])) for u in users] == [("A", 1), ("B", 1)]
        assert (await admin(env, "remove_device", {"user": a["id"], "device": users[0]["devices"][0]["id"]}))[0] == 200
        await asyncio.sleep(0.01)
        assert stream.closed and (await call(env, "GET", "/glass/api/events", token=ta)).status == 401
        assert (await admin(env, "update_user", {"user": b["id"], "limit_usd": 10, "stopped": True}))[0] == 200
        assert (await call(env, "POST", "/glass/api/reset", token=tb)).status == 401
        r = await call(env, "POST", "/glass/join", {"key": a["invite"], "code": "AAAA-AAAA"}, token=None)
        assert r.status == 403 and json.loads(r.body) == {"error": "bad_key"}  # 使った招待は、もう使えない
        for do in env.objects.values():
            do.glass_writers.clear()
    asyncio.run(go())


def test_usage_limit_stops_stt_and_search():
    async def go():
        env = invite_env()
        u = env.accounts.add_user("A", 0.05)
        t = await register(env, u["invite"])
        key = {"provider": "soniox"}
        assert [(await call(env, "POST", "/glass/api/stt-key", key, token=t)).status for _ in range(2)] == [200, 200]  # 10分 = 0.02 ドルずつ
        assert (await call(env, "POST", "/glass/api/stt-key", {"provider": "nope"}, token=t)).status == 429
        env.accounts.update_user(u["id"], 1, False)
        assert (await call(env, "POST", "/glass/api/stt-key", {"provider": "nope"}, token=t)).status == 400
        assert env.accounts.overview()["users"][0]["usage"]["stt_sec"] == 1200  # キーを渡せなかった分は、数えない
        env.accounts.update_user(u["id"], 0.05, False)
        env.objects.clear()  # DO が休止しても、使った量は残る
        r = await call(env, "POST", "/glass/api/stt-key", key, token=t)
        assert r.status == 429 and json.loads(r.body)["error"] == "quota_user"
        env.accounts.record(u["id"], searches=2)
        stream = (await call(env, "GET", "/glass/api/events", token=t)).body
        assert (await call(env, "POST", "/glass/api/utterance", {"text": "昨日スタールに行ってきたんだよ"}, token=t)).status == 200
        await asyncio.sleep(1.5)
        view = json.loads(stream.out[-1][6:])
        assert view["error"] == "今月の上限です。翌月1日に戻ります" and not view["cards"], view
        for do in env.objects.values():
            do.glass_writers.clear()
    asyncio.run(go())


def test_self_host_joins_with_glass_token():
    async def go():
        env = Env()
        t = await register(env, TOKEN)
        assert (await call(env, "POST", "/glass/api/reset", token=t)).status == 200
        assert (await call(env, "POST", "/glass/api/reset")).status == 200  # GLASS_TOKEN をそのまま使う方法も残る
        assert len(env.objects) == 1
        r = await call(env, "POST", "/glass/join", {"key": "wrong", "code": "AAAA-AAAA"}, token=None)
        assert r.status == 403
        for body in (None, {"key": "x"}, ["x"]):
            assert (await call(env, "POST", "/glass/join", body, token=None)).status == 400
    asyncio.run(go())


def test_rate_limit_and_pages():
    async def go():
        seen = []

        def limiter(name, ok):
            async def limit(o):
                seen.append((name, o["key"]))
                return NS(success=ok)
            return NS(limit=limit)
        env = invite_env(GLASS_RATE=limiter("all", True), PAIR_RATE=limiter("pair", False))
        ip = {"cf-connecting-ip": "192.0.2.1"}
        assert (await call(env, "POST", "/glass/api/pair", token=None, headers=ip)).status == 429
        assert (await call(env, "POST", "/glass/join", {"key": "x", "code": "y"}, token=None, headers=ip)).status == 429
        assert (await call(env, "GET", "/glass/api/pair", token="x", headers=ip)).status == 200  # 待っている間の確認は、別に数える
        assert seen == [("all", "192.0.2.1"), ("pair", "192.0.2.1"), ("pair", "192.0.2.1"), ("all", "192.0.2.1")]
        for path in ("/glass/join", "/glass/join.js", "/glass/check/", "/glass/check/check.js", "/glass/common/pair.js"):
            assert (await call(env, "GET", path, token=None)).status == 200, path
        page = await call(env, "GET", "/glass/join", token=None)
        assert page.headers["referrer-policy"] == "no-referrer" and "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert json.loads((await call(env, "GET", "/glass/config.json", token=None)).body)["serverUrl"] == "https://x"
        assert (await call(env, "POST", "/glass/api/reset", {"x": "y" * 30000}, token=env_token(env))).status == 413
    asyncio.run(go())


def env_token(env):
    p = env.accounts.start_pair()
    env.accounts.join(env.accounts.add_user("Z", 1)["invite"], p["code"])
    return p["token"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
