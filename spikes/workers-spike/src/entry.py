"""スパイク: Python Worker + Durable Object + SSE + anthropic SDK(使い捨て。本体ではない)。"""
import asyncio
import json
import time

from js import TextEncoder, TransformStream
from workers import DurableObject, Response, WorkerEntrypoint

import anthropic  # トップレベルで取り込む(デプロイ時のスナップショットに入り、起動の CPU が減る)

# JS のオブジェクトは、トップレベルに持てない(本番のスナップショット化で失敗する)。使う場所で作る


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


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        from urllib.parse import urlparse
        path = urlparse(request.url).path
        # 一時的に公開するので、合言葉(シークレット)が合わないリクエストは拒否する(Anthropic キーの悪用を防ぐ)
        if request.headers.get("x-spike") != self.env.SPIKE_TOKEN:
            return Response("forbidden", status=403)
        if path == "/ping":
            return Response("ok")
        stub = self.env.SESSION.getByName("u1")
        return await stub.fetch(request)


class Session(DurableObject):
    def __init__(self, ctx, env):
        super().__init__(ctx, env)
        self.writers = []

    def emit(self, obj):
        data = TextEncoder.new().encode(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n")
        for w in list(self.writers):
            try:
                asyncio.ensure_future(w.write(data))
            except Exception:
                self.writers.remove(w)

    async def fetch(self, request):
        from urllib.parse import urlparse
        path = urlparse(request.url).path
        if path == "/events":
            ts = TransformStream.new()
            w = ts.writable.getWriter()
            self.writers.append(w)
            self.emit({"hello": time.time()})
            return Response(ts.readable, headers={"content-type": "text/event-stream", "cache-control": "no-cache"})
        if path == "/utterance":
            asyncio.ensure_future(self.analyze())
            return Response("accepted", status=202)
        if path == "/import":
            t = time.time()
            return Response(f"anthropic {anthropic.__version__} imported in {time.time()-t:.2f}s")
        return Response("not found", status=404)

    async def analyze(self):
        patch_anthropic_sse()
        t0 = time.time()
        self.emit({"ev": "start", "t": 0})
        client = anthropic.AsyncAnthropic(api_key=self.env.ANTHROPIC_API_KEY)
        async with client.messages.stream(
            model="claude-haiku-5-5", max_tokens=1500,
            messages=[{"role": "user", "content": "シタール(インドの弦楽器)の弾き方の入門を、検索して1文で。"}],
            tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 1}],
            tool_choice={"type": "tool", "name": "web_search"},
        ) as s:
            async for ev in s:
                self.emit({"ev": ev.type, "t": round(time.time() - t0, 2)})
        self.emit({"ev": "done", "t": round(time.time() - t0, 2)})
