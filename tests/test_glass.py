"""グラス用の入口の検査(費用なし。モックの LLM と、偽の STT 事業者)。

実行: uv run python tests/test_glass.py
"""
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request

TOKEN = "test-token-0123456789abcdef"
os.environ.update(GLASS_TOKEN=TOKEN, SIDEKICK_LLM="mock", SIDEKICK_PRIVACY="strict", SONIOX_API_KEY="real-key", MAX_STT_KEYS_PER_HOUR="2")

import uvicorn

from sidekick import glass_app
from sidekick.app import app
from sidekick.glass import KeyLimiter, STTKeyError, glass_view, read_stt_key, stt_key_request, token_ok

AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASE = ""


def start_server():
    global BASE
    if BASE:
        return
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    BASE = f"http://127.0.0.1:{s.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    threading.Thread(target=server.run, kwargs={"sockets": [s]}, daemon=True).start()
    while not server.started:
        time.sleep(0.05)


def call(method, path, body=None, headers=AUTH):
    start_server()
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, headers={**headers, "Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode()


def fails(status, code, fn, *a):
    try:
        fn(*a)
    except STTKeyError as e:
        assert (e.status, e.code) == (status, code), (e.status, e.code)
        return
    raise AssertionError("通ってしまった")


def test_token():
    assert token_ok(f"Bearer {TOKEN}", TOKEN) and token_ok(f"bearer {TOKEN}", TOKEN)
    for bad in (None, "", "Bearer ", "Bearer x", f"Basic {TOKEN}", TOKEN, "Bearer あ"):
        assert not token_ok(bad, TOKEN), bad
    assert not token_ok("Bearer ", "") and not token_ok("Bearer short", "short")  # 未設定・短すぎる設定は、すべて拒否


def test_key_limiter_and_response():
    now = [0.0]
    lim = KeyLimiter(2, clock=lambda: now[0])
    lim.take(), lim.take()
    fails(429, "stt_key_limit", lim.take)
    now[0] = 3601
    lim.take()
    fails(400, "stt_provider", stt_key_request, "other", "k")
    fails(503, "stt_not_configured", stt_key_request, "soniox", "")
    assert stt_key_request("soniox", "k")[2]["max_session_duration_seconds"] == 600
    assert stt_key_request("soniox", "k", 60)[2]["max_session_duration_seconds"] == 60
    fails(502, "stt_auth", read_stt_key, "soniox", 401, {"error_message": "x"})
    fails(502, "stt_upstream", read_stt_key, "soniox", 0, None)


def test_view_has_only_display_fields():
    card = {"id": "c", "title": "t", "summary": "s", "confidence": "low", "url": "https://source.example", "image": "https://secret.example"}
    snap = {"status": "updated", "error": "", "topic": "", "checking": [], "turns": [{"text": "SECRET"}],
            "moments": [{"id": "m", "topic": "話題", "utterances": [{"text": "SECRET"}], "cards": [card]}]}
    v = glass_view(snap)
    assert v["topic"] == "話題" and v["cards"] == [{"id": "c", "title": "t", "summary": "s", "confidence": "low", "url": "https://source.example"}]
    assert "SECRET" not in json.dumps(v) and "secret" not in json.dumps(v)
    assert glass_view({"moments": []})["cards"] == []


def test_auth_and_cors_only_on_glass_paths():
    code, h, _ = call("OPTIONS", "/glass/api/utterance", headers={})
    assert code == 204 and "authorization" in h["access-control-allow-headers"]
    code, h, _ = call("POST", "/glass/api/utterance", {"text": "x"}, headers={})
    assert code == 401 and h["access-control-allow-origin"] == "*"
    code, h, body = call("GET", "/api/trace", headers={})  # Web 版のパスは、変わらない
    assert code == 200 and h["access-control-allow-origin"] is None
    code, h, body = call("POST", "/glass/api/utterance", {"text": "SECRET" * 1000})
    assert code == 400 and "SECRET" not in body


def test_stt_key():
    seen = []

    def fake(url, headers, body):
        seen.append((url, headers["Authorization"], body))
        return 201, {"api_key": "snx_temp_x", "expires_at": "2026-12-25T00:00:00Z", "extra": 1}

    glass_app._post_json = fake
    code, h, body = call("POST", "/glass/api/stt-key", {"provider": "soniox"})
    assert code == 200 and json.loads(body) == {"provider": "soniox", "api_key": "snx_temp_x", "expires_at": "2026-12-25T00:00:00Z"}
    assert h["cache-control"] == "no-store" and "real-key" not in body
    assert seen[0][2]["single_use"] is True and seen[0][2]["usage_type"] == "transcribe_websocket"
    assert call("POST", "/glass/api/stt-key", {"provider": "nope"})[0] == 400  # 誤った要求は、回数に数えない
    call("POST", "/glass/api/stt-key", {"provider": "soniox"})
    assert call("POST", "/glass/api/stt-key", {"provider": "soniox"})[0] == 429


def test_utterance_to_card_shares_web_session():
    start_server()
    views = []

    def listen():
        req = urllib.request.Request(BASE + "/glass/api/events", headers=AUTH)
        with urllib.request.urlopen(req, timeout=20) as r:
            for raw in r:
                if raw.startswith(b"data:"):
                    views.append(json.loads(raw[5:]))
                    if views[-1]["cards"]:
                        return

    t = threading.Thread(target=listen, daemon=True)
    t.start()
    while not views:
        time.sleep(0.05)
    assert call("POST", "/glass/api/utterance", {"text": "昨日スタールに行ってきたんだよ", "uid": "g1"})[0] == 200
    t.join(15)
    assert [c["title"] for c in views[-1]["cards"]] == ["スタール(カレー店)", "スタール(バー)"]
    assert any(v["checking"] for v in views)
    with urllib.request.urlopen(BASE + "/api/events", timeout=10) as r:  # Web 版の画面にも、同じ会話が出る
        web = json.loads(r.readline()[5:])
    assert web["turns"][0]["uid"] == "glass:g1" and web["cards"][0]["url"]
    assert call("POST", "/glass/api/reset")[0] == 200


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
