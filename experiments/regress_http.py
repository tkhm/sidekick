"""構造の変更で、動作が変わっていないかを確かめる(費用なし)。

モックの LLM で動くサーバーに、決まった会話を HTTP で流し、結果(カード・場面・発話)を、時刻や ID を除いて、JSON にする。
使い方:
  SIDEKICK_LLM=mock SIDEKICK_PORT=8001 uv run sidekick &      # モックのサーバーを別ポートで起動
  uv run python experiments/regress_http.py http://127.0.0.1:8001 experiments/regress/mock_baseline.json     # 基準を保存
  uv run python experiments/regress_http.py http://127.0.0.1:8001 /tmp/now.json && diff <基準> /tmp/now.json  # 比べる
"""
import json
import sys
import time
import urllib.request

BASE = sys.argv[1]
OUT = sys.argv[2]


def call(path, body=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body or {}).encode(), headers={"Content-Type": "application/json"}, method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def snap():
    with urllib.request.urlopen(BASE + "/api/events", timeout=10) as r:
        for raw in r:
            line = raw.decode().strip()
            if line.startswith("data:"):
                return json.loads(line[5:])


def normalize(s):
    return {
        "status": s["status"],
        "topic": s["topic"],
        "error": s["error"],
        "checking": s.get("checking", []),
        "cards": [{k: c[k] for k in ("title", "summary", "url", "confidence")} for c in s["cards"]],
        "moments": [
            {"topic": m["topic"], "note": m["note"], "utterances": [u["text"] for u in m["utterances"]], "cards": [c["title"] for c in m["cards"]]}
            for m in s["moments"]
        ],
        "turns": [{"speaker": t["speaker"], "text": t["text"], "provisional": bool(t.get("provisional"))} for t in s["turns"]],
    }


STEPS = [
    ("昨日スタールに行ってきたんだよ", "other", "u1", False, 9),        # 未知の固有名詞 → 調査 → カード
    ("そうだね", "self", "u2", False, 3),                                  # 短い確定: 解析を起こさない
    ("スタールって何のお店だっけ？", "self", "u3", False, 7),              # 調べ済み: 検索しない
    ("隣のお店にも行ってきたんだけどね本当においしかった", "other", "u4", True, 6),   # 暫定(24字以上): 解析は起きるが検索はしない
    ("隣のお店にも行ってきたんだけどね本当においしかった", "other", "u4", False, 6),  # 同じ文字で確定: 解析し直さない
]
call("/api/reset")
time.sleep(1)
trail = []
for text, sp, uid, prov, wait in STEPS:
    call("/api/utterance", {"text": text, "speaker": sp, "uid": uid, "provisional": prov})
    time.sleep(wait)
    trail.append({"after": text[:12] + ("(暫定)" if prov else ""), "state": normalize(snap())})
result = {"steps": trail}
json.dump(result, open(OUT, "w"), ensure_ascii=False, indent=1, sort_keys=True)
print("保存:", OUT, "/ 最終: カード", len(trail[-1]["state"]["cards"]), "件、場面", len(trail[-1]["state"]["moments"]), "、発話", len(trail[-1]["state"]["turns"]))
