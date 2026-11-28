"""保存したトレースの発話(暫定の文字も含めて)を、元のタイミングのまま、いまのサーバーに流し込む。

使い方: uv run python experiments/replay.py experiments/traces/<ファイル>.json "<ラベル>" [倍速]
同じ入力で、設計を変える前後を比べるための道具。流し終えたら、結果を自動で保存し、集計を出す。
サーバーは起動しておくこと(http://127.0.0.1:8000)。
"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"


def post(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body or {}).encode(), headers={"Content-Type": "application/json"}, method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def main(path, label, speed=1.0):
    d = json.load(open(path))
    utt = sorted((e for e in d["trace"] if e["type"] == "utt"), key=lambda e: e["t"])
    t0 = utt[0]["t"]
    post("/api/reset")
    start = time.time()
    for e in utt:
        wait = (e["t"] - t0) / speed - (time.time() - start)
        if wait > 0:
            time.sleep(wait)
        body = {"text": e["text"], "speaker": e.get("speaker", "unknown"), "provisional": bool(e.get("provisional")), "uid": e.get("uid") or f"r-{e['seq']}"}
        if e.get("heard_ms") is not None:
            body["heard_ms"] = e["heard_ms"]
        post("/api/utterance", body)
    time.sleep(25)  # 残りの解析が終わるのを待つ
    saved = post("/api/trace/save", {"label": label})["path"]
    print("保存:", saved)
    subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "scripts" / "summarize_trace.py"), saved])


main(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 1.0)
