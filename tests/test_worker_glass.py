"""Worker の入口の経路の検査(費用なし)。Workers の実行環境を偽物に置き換え、entry.py をそのまま動かす。

確かめるのは、トークンで入れるのがグラス用のパスだけで、ほかは Access で拒否されたままであること。実行環境そのものの動作は、pywrangler dev で確かめる。
実行: uv run python tests/test_worker_glass.py
"""
import asyncio
import json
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


class Writer:
    def __init__(self):
        self.out = []

    async def write(self, data):
        self.out.append(data)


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


class Env(NS):
    def __init__(self, **kw):
        super().__init__(**{"ACCESS_AUD": "aud", "ACCESS_TEAM_DOMAIN": "team", "ANTHROPIC_API_KEY": "real-llm", "SONIOX_API_KEY": "real-stt",
                            "GLASS_TOKEN": TOKEN, "GLASS_USER": "Me@example.com", "METRICS_SALT": "salt", **kw})
        self.objects = {}

        async def asset(url):
            return Resp("asset")
        self.ASSETS = NS(fetch=asset)
        self.USER_SESSION = NS(getByName=lambda n: self.objects.setdefault(n, entry.UserSession(None, self)))


async def call(env, method, path, body=None, token=TOKEN):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return await entry.Default(None, env).fetch(Req(f"https://x{path}", {"method": method, "headers": headers, "body": body and json.dumps(body)}))


def test_token_opens_only_glass_paths():
    async def go():
        env = Env()
        for path in ("/", "/detail", "/trace", "/static/app.js", "/api/events", "/api/trace", "/glass", "/glass/", "/glassy", "/glass/apix"):
            assert (await call(env, "GET", path)).status == 403, path
        assert (await call(env, "POST", "/api/utterance", {"text": "x"})).status == 403
        assert (await call(env, "POST", "/glass/api/reset", token=None)).status == 401
        assert (await call(env, "POST", "/glass/api/reset", token="wrong")).status == 401
        for path in ("/glass/api/trace", "/glass/api/../../api/trace", "/glass/api/events/x"):
            assert (await call(env, "GET", path)).status == 404, path
        r = await call(env, "OPTIONS", "/glass/api/utterance", token=None)
        assert r.status == 204 and r.headers["access-control-allow-origin"] == "*"
        assert not env.objects  # 拒否した要求では、DO を起こさない
        assert (await call(Env(GLASS_TOKEN=None), "POST", "/glass/api/reset")).status == 403  # 設定がなければ、いままでどおり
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
        assert glass[-1]["cards"][0]["title"] == "スタール(カレー店)" and "url" not in glass[-1]["cards"][0] and "turns" not in glass[-1]
        assert all(a != b for a, b in zip(glass, glass[1:]))  # 同じ表示は、送り直さない
        assert len(web.out) > len(glass) and json.loads(web.out[-1][6:])["turns"][0]["uid"] == "glass:g1"  # Web 版には、全体が届く
        do.writers.clear(), do.glass_writers.clear()
    asyncio.run(go())


def test_stt_key_limit():
    async def go():
        env = Env(MAX_STT_KEYS_PER_HOUR="1")
        r = await call(env, "POST", "/glass/api/stt-key", {"provider": "soniox"})
        assert r.status == 200 and json.loads(r.body)["api_key"] == "snx_temp_x" and "real-stt" not in r.body
        assert sent_to_provider[0][1]["headers"]["Authorization"] == "Bearer real-stt"
        r = await call(env, "POST", "/glass/api/stt-key", {"provider": "soniox"})
        assert r.status == 429 and json.loads(r.body)["error"] == "stt_key_limit" and len(sent_to_provider) == 1
    asyncio.run(go())


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
