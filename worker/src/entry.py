"""Cloudflare Workers の入口(薄いアダプタ)。核(sidekick/session.py など)は、ローカルと共通。

- Worker: 認証(Access の JWT を検証)→ 利用者の仮名IDの Durable Object に渡す。画面(静的ファイル)も、ここを通す。
- Durable Object(Registry): 1つだけ。グラス利用者の登録と、月ごとの使用量を保存する。会話の中身は受け取らない。
- Durable Object(UserSession): 利用者ごとに1つ。Session(核)を持ち、SSE を配信する。
プライバシー: 厳格モード固定。トレース・指標・ログに会話の中身を残さない。ストレージに書くのは Registry の登録と使用量だけ。print もしない。
"""

import asyncio
import json
import re
import time
import warnings
from urllib.parse import urlparse

import anthropic  # トップレベルで取り込む(デプロイ時のスナップショットに入り、起動の CPU が減る)
from js import Object, Request, TextEncoder, TransformStream, URL
from pyodide.ffi import to_js
from workers import DurableObject, Response, WorkerEntrypoint

from sidekick.accounts import OPS, SELF, AccountError, Accounts
from sidekick.access import AccessError, b64url, verify_access_jwt
from sidekick.glass import CORS_HEADERS, DEFAULT_KEYS_PER_HOUR, KEY_SESSION_SEC, PREFIX, KeyLimiter, STTKeyError, glass_view, read_stt_key, stt_key_request, token_ok
from sidekick.glass_llm import glass_uid, with_glass
from sidekick.images import MAX_BYTES, UA, _OgParser
from sidekick.llm import AnthropicLLM
from sidekick.metering import MeteredLLM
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

# anthropic の既定の設定のうち、Workers では効かない2つの知らせ。害はなく、ログではエラーに見えるので、これだけを消す
warnings.filterwarnings("ignore", r"The following transport option\(s\) are not supported on Emscripten and will be ignored: limits, socket_options\.", UserWarning)

# JS のオブジェクトは、トップレベルに持てない(deploy のスナップショット化で失敗する)。使う場所で作る。
JSON_HEADERS = {"content-type": "application/json", "cache-control": "no-store"}
PAGES = {"/": "/glance.html", "/detail": "/detail.html", "/trace": "/trace.html"}
# ログインなしで開けるファイル。登録ページと、ブラウザの確認画面
GLASS_PAGES = {"/glass/join": "/join.html", "/glass/join.js": "/join.js", "/glass/check/": "/glass/check/index.html"}
GLASS_ASSET = re.compile(r"/glass/(check|common)/[a-z]+\.js")
ADMIN_OPS = {"overview", "add_user", "invite", "update_user", "remove_user", "remove_device"}
MAX_BODY = 20000  # グラス用の入口で受ける本文の上限(文字)
PAGE_HEADERS = {
    "cache-control": "no-store", "referrer-policy": "no-referrer", "x-content-type-options": "nosniff",
    "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
}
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


# ---------------------------------------------------------------- グラス用の入口(ADR-G06、G11)
GLASS_ROUTES = {("GET", "events"), ("POST", "utterance"), ("POST", "reset"), ("POST", "stt-key")}


def glass_json(obj, status=200):
    return Response(json.dumps(obj, ensure_ascii=False), status=status, headers={**JSON_HEADERS, **CORS_HEADERS})


def glass_open(env) -> bool:
    """グラス用の入口を開くか。GLASS_TOKEN があれば1人用、GLASS_INVITE=1 なら招待制。どちらもなければ、すべて Access で拒否する。"""
    return bool(getattr(env, "GLASS_TOKEN", None)) or str(getattr(env, "GLASS_INVITE", "") or "") == "1"


async def registry(env, op: str, **kw) -> dict:
    """登録と使用量の保存先に頼む。断られたら AccountError。"""
    r = await env.REGISTRY.getByName("main").fetch(Request.new(f"https://do.internal/{op}", js({"method": "POST", "body": json.dumps(kw)})))
    data = json.loads(await r.text())
    if r.status != 200:
        raise AccountError(r.status, data["error"])
    return data


async def within_rate(env, name: str, request) -> bool:
    """接続元ごとの回数制限。費用の上限ではなく、大量の要求を保存先の手前で断るためのもの。"""
    limiter = getattr(env, name, None)
    if limiter is None:
        return True
    return bool((await limiter.limit(js({"key": request.headers.get("cf-connecting-ip") or "unknown"}))).success)


def bearer(request) -> str:
    scheme, _, token = (request.headers.get("Authorization") or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def glass_user(env, account: str) -> str:
    """会話を持つ DO の名前。1人用で GLASS_USER に Access と同じメールを入れると、Web 版と同じ会話になる。"""
    name = str(getattr(env, "GLASS_USER", "") or "glass") if account == SELF else f"glass:{account}"
    return pseudo_id(name, str(getattr(env, "METRICS_SALT", "") or ""))


async def glass_page(env, request, path: str):
    """登録ページと確認画面。該当しなければ None。"""
    if request.method != "GET":
        return None
    if path == "/glass/config.json":
        u = urlparse(request.url)
        return json_response({"serverUrl": f"{u.scheme}://{u.netloc}", "sttProvider": "soniox", "languages": ["ja"]})
    asset = GLASS_PAGES.get(path) or (path if GLASS_ASSET.fullmatch(path) else None)
    if asset is None:
        return None
    r = await env.ASSETS.fetch(f"https://assets.internal{asset}")
    return with_page_headers(r) if path.startswith("/glass/join") else r


def with_page_headers(r):
    return Response(r.body, status=r.status, headers={"content-type": r.headers.get("content-type") or "text/html", **PAGE_HEADERS})


async def glass_join(request, env):
    """登録ページから届く。招待を持つ人だけが通る。同じ場所のページからだけ呼ぶので、CORS は付けない。"""
    try:
        b = json.loads(await request.text())
        return json_response(await registry(env, "join", key=str(b["key"])[:200], code=str(b["code"])[:40]))
    except AccountError as e:
        return json_response({"error": e.code}, e.status)
    except (ValueError, KeyError, TypeError):
        return json_response({"error": "bad_request"}, 400)


async def glass_pair(request, env):
    try:
        if request.method == "POST":
            return glass_json(await registry(env, "start_pair"))
        return glass_json(await registry(env, "pair_state", token=bearer(request)[:200]))
    except AccountError as e:
        return glass_json({"error": e.code}, e.status)


async def glass_fetch(request, env, path: str):
    """Access の代わりに、端末のトークンを検証して、DO に渡す。CORS のヘッダーは、ここで付ける。"""
    if request.method == "OPTIONS":
        return Response(None, status=204, headers=CORS_HEADERS)
    pairing = path == PREFIX + "pair" and request.method in ("GET", "POST")
    if not await within_rate(env, "GLASS_RATE", request) or (pairing and request.method == "POST" and not await within_rate(env, "PAIR_RATE", request)):
        return glass_json({"error": "too_many_requests"}, 429)
    if pairing:
        return await glass_pair(request, env)
    # GLASS_TOKEN をそのまま使うこともできる(手元の確認やシミュレーター用)
    if token_ok(request.headers.get("Authorization"), str(getattr(env, "GLASS_TOKEN", "") or "")):
        account = SELF
    else:
        token = bearer(request)[:200]
        account = (await registry(env, "auth", token=token))["user"] if token else None
    if not account:
        return glass_json({"error": "unauthorized"}, 401)
    if (request.method, path[len(PREFIX):]) not in GLASS_ROUTES:
        return glass_json({"error": "not found"}, 404)
    init = {"method": request.method, "headers": {"content-type": "application/json"}}
    if request.method == "POST":
        init["body"] = await request.text()
        if len(init["body"]) > MAX_BODY:
            return glass_json({"error": "too large"}, 413)
    user = glass_user(env, account)
    r = await env.USER_SESSION.getByName(user).fetch(Request.new(f"https://do.internal{path}?u={user}&a={account}", js(init)))
    headers = {k: r.headers.get(k) for k in ("content-type", "cache-control") if r.headers.get(k)}
    return Response(r.body, status=r.status, headers={**headers, **CORS_HEADERS})


# ---------------------------------------------------------------- 管理画面(Access の後ろ。ADMIN_EMAIL の人だけ)
async def admin_fetch(request, env, path: str, user: str):
    email = str(getattr(env, "ADMIN_EMAIL", "") or "")
    if not email or user != pseudo_id(email, str(getattr(env, "METRICS_SALT", "") or "")):
        return Response("forbidden", status=403)
    if request.method == "GET" and path in ("/admin", "/admin/admin.js"):
        return with_page_headers(await env.ASSETS.fetch("https://assets.internal/admin.html" if path == "/admin" else "https://assets.internal/admin.js"))
    op = path[len("/admin/api/"):] if path.startswith("/admin/api/") else ""
    # JSON 以外を断る。ほかのサイトのフォームからは、JSON を送れない
    if op not in ADMIN_OPS or request.method != "POST" or not (request.headers.get("content-type") or "").startswith("application/json"):
        return Response("not found", status=404)
    try:
        kw = json.loads(await request.text())
        result = await registry(env, op, **kw)
        if op in ("update_user", "remove_user", "remove_device"):  # つながっている端末を切る。使える端末は、すぐつなぎ直してくる
            name = glass_user(env, str(kw["user"]))
            await env.USER_SESSION.getByName(name).fetch(Request.new(f"https://do.internal/internal/drop?u={name}", js({"method": "POST"})))
        return json_response(result)
    except AccountError as e:
        return json_response({"error": e.code}, e.status)
    except (ValueError, KeyError, TypeError):
        return json_response({"error": "bad_request"}, 400)


def stt_key_sec(env) -> int:
    """1本のキーで聞き取れる秒数。STT_KEY_SEC は、切り替えを短い時間で確かめるために縮めるときだけ使う。"""
    return min(int(str(getattr(env, "STT_KEY_SEC", "") or KEY_SESSION_SEC)), KEY_SESSION_SEC)


async def issue_stt_key(env, limiter: KeyLimiter, body: str) -> dict:
    from js import AbortSignal, fetch

    try:
        b = json.loads(body)
        provider = str(b.get("provider", "")) if isinstance(b, dict) else ""
    except ValueError:
        provider = ""
    url, headers, payload = stt_key_request(provider, str(getattr(env, "SONIOX_API_KEY", "") or ""), stt_key_sec(env))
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
        if str(getattr(env, "KILL_SWITCH", "") or "") == "1":  # 緊急停止(費用・不正の対処。入れ方は worker/README.md)
            return Response("停止中", status=503)
        path = urlparse(request.url).path
        if path.startswith("/glass/") and glass_open(env):
            if path.startswith(PREFIX):
                return await glass_fetch(request, env, path)
            if path == "/glass/join" and request.method == "POST":
                if not await within_rate(env, "PAIR_RATE", request):
                    return json_response({"error": "too_many_requests"}, 429)
                return await glass_join(request, env)
            page = await glass_page(env, request, path)
            if page is not None:
                return page
        user = await authenticate(request, env)
        if user is None:
            return Response("forbidden", status=403)
        if path == "/admin" or path.startswith("/admin/"):
            return await admin_fetch(request, env, path, user)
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


# ---------------------------------------------------------------- Durable Object(登録と使用量。1つだけ)
class Registry(DurableObject):
    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.accounts = Accounts(self._sql, self_key=str(getattr(env, "GLASS_TOKEN", "") or ""),
                                 total_usd=float(str(getattr(env, "TOTAL_LIMIT_USD", "") or 50)))

    def _sql(self, query: str, *args) -> list[dict]:
        return [dict(row) for row in self.ctx.storage.sql.exec(query, *args).toArray()]  # ctx は、値を Python の型にして返す

    async def fetch(self, request):
        op = urlparse(request.url).path[1:]
        if op not in OPS:
            return json_response({"error": "not_found"}, 404)
        try:
            result = getattr(self.accounts, op)(**json.loads(await request.text()))
        except AccountError as e:
            return json_response({"error": e.code}, e.status)
        except (TypeError, ValueError, AttributeError):  # 項目の過不足や型の誤り。例外の内容は出さない
            return json_response({"error": "bad_request"}, 400)
        return json_response({"user": result} if op == "auth" else result)


# ---------------------------------------------------------------- Durable Object(利用者ごと)
class UserSession(DurableObject):
    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.writers: list = []
        self.glass_writers: list = []  # グラス用の接続(絞った状態だけを送る)
        self.glass_last = ""
        self.key_limiter = KeyLimiter(int(str(getattr(env, "MAX_STT_KEYS_PER_HOUR", "") or DEFAULT_KEYS_PER_HOUR)))
        self.account = ""  # グラスから使われたときの利用者。使用量をこの人に付ける
        self.near_limit = False
        self.session: Session | None = None
        self.pinging = False

    def _session(self, user: str) -> Session:
        if self.session is None:
            e = self.env
            llm = AnthropicLLM("claude-haiku-5-5", "web_search_20250305", "disabled", "disabled", api_key=str(e.ANTHROPIC_API_KEY))
            if glass_open(e):  # グラスから来た発話にだけ、グラス用の基準を使う
                llm = with_glass(llm)
            if self.account:
                llm = MeteredLLM(llm, self._quota, self._record)
            cfg = SessionConfig(
                max_runs_per_min=int(str(getattr(e, "MAX_RUNS_PER_MIN", "20") or 20)),
                max_searches_per_hour=int(str(getattr(e, "MAX_SEARCHES_PER_HOUR", "150") or 150)),
            )
            self.session = Session(llm, user=user, publish=self._publish, fetch_image=fetch_image,
                                   metrics=AEMetrics(getattr(e, "METRICS", None)), privacy=STRICT, config=cfg)
        return self.session

    async def _quota(self) -> dict:
        return await registry(self.env, "quota", user=self.account)

    async def _record(self, **used) -> None:
        self.near_limit = (await registry(self.env, "record", user=self.account, **used))["near"]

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

    async def _close(self, w) -> None:
        try:
            await w.close()
        except Exception:  # すでに切れている
            pass

    def _publish(self, data: str) -> None:
        self._write(f"data: {data}\n\n", self.writers)
        if self.glass_writers:
            view = json.dumps(glass_view(json.loads(data), self.near_limit), ensure_ascii=False)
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
        q = dict(p.split("=", 1) for p in url.query.split("&") if "=" in p)
        user = q.get("u", "")
        if not user:
            return Response("bad request", status=400)
        if url.path == "/internal/drop":
            for w in self.glass_writers:
                asyncio.ensure_future(self._close(w))
            self.glass_writers = []
            return json_response({"ok": True})
        if q.get("a") and not self.account:
            self.account = q["a"]
            if self.session is not None:  # Web 版が先に使っていた会話。ここから数え始める
                self.session.llm = MeteredLLM(self.session.llm, self._quota, self._record)
        s = self._session(user)
        glass = url.path.startswith(PREFIX)
        path = f"/api/{url.path[len(PREFIX):]}" if glass else url.path
        if glass and path == "/api/stt-key" and request.method == "POST":
            quota = await registry(self.env, "reserve_stt", user=self.account, seconds=stt_key_sec(self.env))
            if not quota["ok"]:
                return json_response({"error": quota["code"]}, 429)
            self.near_limit = quota["near"]
            try:
                return json_response(await issue_stt_key(self.env, self.key_limiter, await request.text()))
            except STTKeyError as e:  # キーを渡していないので、先に数えた分を戻す
                await self._record(stt_sec=-stt_key_sec(self.env))
                return json_response({"error": e.code}, e.status)
        if path == "/api/events" and request.method == "GET":
            ts = TransformStream.new()
            w = ts.writable.getWriter()
            state = s.snapshot()
            if glass:
                state = glass_view(state, self.near_limit)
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
