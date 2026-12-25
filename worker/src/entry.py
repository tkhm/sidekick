"""Cloudflare Workers の入口(薄いアダプタ)。核(sidekick/session.py など)は、ローカルと共通。

- Worker: 認証(Access の JWT を検証)→ 利用者の仮名IDの Durable Object に渡す。画面(静的ファイル)も、ここを通す。
- Durable Object(UserSession): 利用者ごとに1つ。Session(核)を持ち、SSE を配信する。
プライバシー: 厳格モード固定。トレース・指標・ログに会話の中身を残さない。DO のストレージ(SQL)は使わない。print もしない。
"""

import asyncio
import json
import time
from urllib.parse import urlparse

import anthropic  # トップレベルで取り込む(デプロイ時のスナップショットに入り、起動の CPU が減る)
from js import Object, Request, TextEncoder, TransformStream, URL
from pyodide.ffi import to_js
from workers import DurableObject, Response, WorkerEntrypoint

from sidekick.access import AccessError, b64url, verify_access_jwt
from sidekick.glass import CORS_HEADERS, DEFAULT_KEYS_PER_HOUR, PREFIX, KeyLimiter, STTKeyError, glass_view, read_stt_key, stt_key_request, token_ok
from sidekick.glass_llm import glass_uid, with_glass
from sidekick.images import MAX_BYTES, UA, _OgParser
from sidekick.llm import AnthropicLLM
from sidekick.metrics import to_datapoint
from sidekick.privacy import STRICT, pseudo_id
from sidekick.session import Session, SessionConfig, Utterance


def patch_anthropic_sse():
    """Workers 上の httpx2 は、応答を memoryview で返す。anthropic の SSE 解析は bytes を期待するので、変換を挟む。"""
    from anthropic import _streaming as st

    async def conv(it):
        async for c in it:
            yield bytes(c)

    orig = st.SSEDecoder.aiter_bytes

    async def aiter_bytes(self, iterator):
        async for sse in orig(self, conv(iterator)):
            yield sse

    st.SSEDecoder.aiter_bytes = aiter_bytes


patch_anthropic_sse()

# JS のオブジェクトは、トップレベルに持てない(deploy のスナップショット化で失敗する)。使う場所で作る。
JSON_HEADERS = {"content-type": "application/json", "cache-control": "no-store"}
PAGES = {"/": "/glance.html", "/detail": "/detail.html", "/trace": "/trace.html"}
PING_SEC = 15
JWKS_TTL = 3600
_jwks: dict = {"at": 0.0, "data": {"keys": []}, "forced": 0.0}  # 公開鍵(Python のデータ。JS のオブジェクトは入れない)


def js(obj):
    return to_js(obj, dict_converter=Object.fromEntries)


def json_response(obj, status=200):
    return Response(json.dumps(obj, ensure_ascii=False), status=status, headers=JSON_HEADERS)


# ---------------------------------------------------------------- 認証
async def rsa_verify(jwk: dict, sig: bytes, signed: bytes) -> bool:
    from js import Uint8Array, crypto

    algo = js({"name": "RSASSA-PKCS1-v1_5", "hash": "SHA-256"})
    key = await crypto.subtle.importKey("jwk", js({k: jwk[k] for k in ("kty", "n", "e") if k in jwk} | {"alg": "RS256"}), algo, False, js(["verify"]))
    return bool(await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, Uint8Array.new(list(sig)), Uint8Array.new(list(signed))))


async def jwks_get(team_domain: str, force: bool) -> dict:
    from js import fetch

    now = time.time()
    if (now - _jwks["at"] < JWKS_TTL and not force) or (force and now - _jwks["forced"] < 60):  # 強制の取り直しは、1分に1回まで
        return _jwks["data"]
    if force:
        _jwks["forced"] = now
    r = await fetch(f"https://{team_domain}.cloudflareaccess.com/cdn-cgi/access/certs")
    if r.ok:
        _jwks["data"] = json.loads(await r.text())
        _jwks["at"] = now
    return _jwks["data"]


async def authenticate(request, env) -> str | None:
    """利用者の仮名IDを返す。認証できなければ None。設定が空なら、開発用の利用者(DEV_USER)だけを認める。"""
    aud, team = str(env.ACCESS_AUD or ""), str(env.ACCESS_TEAM_DOMAIN or "")
    salt = str(getattr(env, "METRICS_SALT", "") or "")
    if not aud or not team:
        dev = getattr(env, "DEV_USER", None)  # ローカルの .dev.vars にだけ置く。本番には置かない(置いても、Access の設定があれば無視される)
        return pseudo_id(str(dev), salt) if dev else None
    token = request.headers.get("Cf-Access-Jwt-Assertion")
    if not token:
        return None
    static_jwks = None
    if getattr(env, "ACCESS_JWKS", None):  # テスト専用: 公開鍵を固定する(本番では設定しない。鍵が入れ替わるので)
        fixed = json.loads(str(env.ACCESS_JWKS))

        async def static_jwks(force):
            return fixed
    try:
        claims = await verify_access_jwt(
            token, aud=aud, issuer=f"https://{team}.cloudflareaccess.com",
            jwks_get=static_jwks if static_jwks else (lambda force: jwks_get(team, force)), rsa_verify=rsa_verify,
        )
    except AccessError:
        return None
    return pseudo_id(str(claims.get("email") or claims.get("sub")), salt)


# ---------------------------------------------------------------- グラス用の入口(ADR-G06、G07)
GLASS_ROUTES = {("GET", "events"), ("POST", "utterance"), ("POST", "reset"), ("POST", "stt-key")}


def glass_json(obj, status=200):
    return Response(json.dumps(obj, ensure_ascii=False), status=status, headers={**JSON_HEADERS, **CORS_HEADERS})


async def glass_fetch(request, env, path: str):
    """Access の代わりに、グラス用トークンを検証して、DO に渡す。CORS のヘッダーは、ここで付ける。"""
    if request.method == "OPTIONS":
        return Response(None, status=204, headers=CORS_HEADERS)
    if not token_ok(request.headers.get("Authorization"), str(env.GLASS_TOKEN)):
        return glass_json({"error": "unauthorized"}, 401)
    if (request.method, path[len(PREFIX):]) not in GLASS_ROUTES:
        return glass_json({"error": "not found"}, 404)
    # GLASS_USER に Access と同じメールを入れると、Web 版と同じ会話になる(あとで Web 版の画面で見返せる)
    user = pseudo_id(str(getattr(env, "GLASS_USER", "") or "glass"), str(getattr(env, "METRICS_SALT", "") or ""))
    init = {"method": request.method, "headers": {"content-type": "application/json"}}
    if request.method == "POST":
        init["body"] = await request.text()
    r = await env.USER_SESSION.getByName(user).fetch(Request.new(f"https://do.internal{path}?u={user}", js(init)))
    headers = {k: r.headers.get(k) for k in ("content-type", "cache-control") if r.headers.get(k)}
    return Response(r.body, status=r.status, headers={**headers, **CORS_HEADERS})


async def issue_stt_key(env, limiter: KeyLimiter, body: str) -> dict:
    from js import AbortSignal, fetch

    try:
        b = json.loads(body)
        provider = str(b.get("provider", "")) if isinstance(b, dict) else ""
    except ValueError:
        provider = ""
    url, headers, payload = stt_key_request(provider, str(getattr(env, "SONIOX_API_KEY", "") or ""))
    limiter.take()
    try:
        r = await fetch(url, js({"method": "POST", "headers": headers, "body": json.dumps(payload), "signal": AbortSignal.timeout(10000)}))
        status, data = r.status, json.loads(await r.text())
    except Exception:  # 圏外、時間切れ、JSON でない応答(例外の内容は出さない)
        status, data = 0, None
    return read_stt_key(provider, status, data)


# ---------------------------------------------------------------- 画像(og:image)
async def fetch_image(url: str | None) -> str | None:
    """カードの出典ページから og:image を取る(Workers の fetch)。内部宛ての URL は、そもそも届かないが、形も確かめる。"""
    from js import AbortSignal, fetch

    try:
        p = urlparse(url or "")
        host = p.hostname or ""
        if p.scheme not in ("http", "https") or p.port not in (None, 80, 443) or "." not in host or host.replace(".", "").isdigit() or host.startswith("["):
            return None
        r = await fetch(url, js({"headers": {"User-Agent": UA, "Accept": "text/html"}, "signal": AbortSignal.timeout(4000)}))
        if not r.ok or "html" not in (r.headers.get("content-type") or ""):
            return None
        reader, buf, size = r.body.getReader(), [], 0
        while size < MAX_BYTES:
            chunk = await reader.read()
            if chunk.done:
                break
            b = bytes(chunk.value.to_py())
            buf.append(b)
            size += len(b)
        await reader.cancel()
        parser = _OgParser()
        parser.feed(b"".join(buf).decode("utf-8", errors="ignore"))
        if not parser.image:
            return None
        from urllib.parse import urljoin

        img = urljoin(r.url, parser.image)
        return img if urlparse(img).scheme in ("http", "https") else None
    except Exception:  # 画像は付加情報。失敗しても何もしない(例外の内容も出さない)
        return None


# ---------------------------------------------------------------- 指標(Analytics Engine)
class AEMetrics:
    def __init__(self, binding) -> None:
        self.binding = binding

    def record(self, event: dict) -> None:
        dp = to_datapoint(event)
        if dp is not None and self.binding is not None:
            self.binding.writeDataPoint(js(dp))


# ---------------------------------------------------------------- Worker
class Default(WorkerEntrypoint):
    async def fetch(self, request):
        env = self.env
        if str(getattr(env, "KILL_SWITCH", "") or "") == "1":  # 緊急停止(費用・不正の対処。ダッシュボードで変数を入れる)
            return Response("停止中", status=503)
        path = urlparse(request.url).path
        if path.startswith(PREFIX) and getattr(env, "GLASS_TOKEN", None):  # 設定がなければ、いままでどおり Access で拒否する
            return await glass_fetch(request, env, path)
        user = await authenticate(request, env)
        if user is None:
            return Response("forbidden", status=403)
        if path.startswith("/api/"):
            body = await request.text() if request.method == "POST" else None
            init = {"method": request.method, "headers": {"content-type": "application/json"}}
            if body is not None:
                init["body"] = body
            url = f"https://do.internal{path}?u={user}"
            return await env.USER_SESSION.getByName(user).fetch(Request.new(url, js(init)))
        if request.method != "GET":
            return Response("not found", status=404)
        asset = PAGES.get(path) or (path[len("/static"):] if path.startswith("/static/") else None)
        if asset is None or ".." in asset:
            return Response("not found", status=404)
        return await env.ASSETS.fetch(f"https://assets.internal{asset}")


# ---------------------------------------------------------------- Durable Object(利用者ごと)
class UserSession(DurableObject):
    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.writers: list = []
        self.glass_writers: list = []  # グラス用の接続(絞った状態だけを送る)
        self.glass_last = ""
        self.key_limiter = KeyLimiter(int(str(getattr(env, "MAX_STT_KEYS_PER_HOUR", "") or DEFAULT_KEYS_PER_HOUR)))
        self.session: Session | None = None
        self.pinging = False

    def _session(self, user: str) -> Session:
        if self.session is None:
            e = self.env
            llm = AnthropicLLM("claude-haiku-5-5", "web_search_20250305", "disabled", "disabled", api_key=str(e.ANTHROPIC_API_KEY))
            if getattr(e, "GLASS_TOKEN", None):  # グラスから来た発話にだけ、グラス用の基準を使う
                llm = with_glass(llm)
            cfg = SessionConfig(
                max_runs_per_min=int(str(getattr(e, "MAX_RUNS_PER_MIN", "20") or 20)),
                max_searches_per_hour=int(str(getattr(e, "MAX_SEARCHES_PER_HOUR", "150") or 150)),
            )
            self.session = Session(llm, user=user, publish=self._publish, fetch_image=fetch_image,
                                   metrics=AEMetrics(getattr(e, "METRICS", None)), privacy=STRICT, config=cfg)
        return self.session

    def _write(self, text: str, writers: list) -> None:
        data = TextEncoder.new().encode(text)
        for w in list(writers):
            asyncio.ensure_future(self._safe_write(w, data))

    async def _safe_write(self, w, data) -> None:
        try:
            await w.write(data)
        except Exception:  # 切断。接続を外す
            for writers in (self.writers, self.glass_writers):
                if w in writers:
                    writers.remove(w)

    def _publish(self, data: str) -> None:
        self._write(f"data: {data}\n\n", self.writers)
        if self.glass_writers:
            view = json.dumps(glass_view(json.loads(data)), ensure_ascii=False)
            if view != self.glass_last:  # 発話が増えただけなら、グラスの表示は変わらない
                self.glass_last = view
                self._write(f"data: {view}\n\n", self.glass_writers)

    async def _ping_loop(self) -> None:
        """接続を保つ(プロキシに切られないため)。接続が無くなったら終わる。"""
        self.pinging = True
        try:
            while self.writers or self.glass_writers:
                await asyncio.sleep(PING_SEC)
                self._write(": ping\n\n", self.writers + self.glass_writers)
        finally:
            self.pinging = False

    async def fetch(self, request):
        url = urlparse(request.url)
        user = (dict(p.split("=", 1) for p in url.query.split("&") if "=" in p)).get("u", "")
        if not user:
            return Response("bad request", status=400)
        s = self._session(user)
        glass = url.path.startswith(PREFIX)
        path = f"/api/{url.path[len(PREFIX):]}" if glass else url.path
        if glass and path == "/api/stt-key" and request.method == "POST":
            try:
                return json_response(await issue_stt_key(self.env, self.key_limiter, await request.text()))
            except STTKeyError as e:
                return json_response({"error": e.code}, e.status)
        if path == "/api/events" and request.method == "GET":
            ts = TransformStream.new()
            w = ts.writable.getWriter()
            state = s.snapshot()
            if glass:
                state = glass_view(state)
                self.glass_last = json.dumps(state, ensure_ascii=False)
            (self.glass_writers if glass else self.writers).append(w)
            # 応答を返す前に await しない(読み手がまだ居ないので、書き込みが終わらず、固まる)
            asyncio.ensure_future(self._safe_write(w, TextEncoder.new().encode(f"data: {json.dumps(state, ensure_ascii=False)}\n\n")))
            if not self.pinging:
                asyncio.ensure_future(self._ping_loop())
            return Response(ts.readable, headers={"content-type": "text/event-stream", "cache-control": "no-cache, no-store"})
        if path == "/api/utterance" and request.method == "POST":
            try:
                b = json.loads(await request.text())
                text = b["text"]
                speaker = b.get("speaker", "unknown")
                uid = b.get("uid")
                heard = b.get("heard_ms")
                if not (isinstance(text, str) and 1 <= len(text) <= 2000) or speaker not in ("self", "other", "unknown") \
                        or not (uid is None or (isinstance(uid, str) and len(uid) <= 40)) \
                        or not (heard is None or (isinstance(heard, int) and 0 <= heard <= 600_000)):
                    raise ValueError
            except Exception:
                return json_response({"error": "bad request"}, 400)
            s.add_turn(Utterance(text=text, speaker=speaker, heard_ms=heard, uid=glass_uid(uid) if glass else uid, provisional=bool(b.get("provisional"))))
            return json_response({"ok": True})
        if path == "/api/reset" and request.method == "POST":
            s.reset()
            return json_response({"ok": True})
        if path == "/api/trace" and request.method == "GET":
            return json_response({"now": time.time(), "events": s.trace})  # strict: 中身を含まない
        return Response("not found", status=404)
