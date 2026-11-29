"""判定(triage)の評価。「調べるべき会話」「調べない会話」を並べて、判定が合っているかを測る。

使い方: uv run python experiments/eval_triage.py [--thinking default|disabled] [--runs 2]
費用: 検索なしの短い呼び出し。1回約0.001ドル未満。
プロンプトや設定を変えたら、これを回して、結果を前後で比べる。
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sidekick.dedupe import dedupe_queries  # noqa: E402
from sidekick.llm import AnthropicLLM  # noqa: E402

CASES = json.loads((Path(__file__).parent / "eval" / "triage_cases.json").read_text())


async def run_case(llm, case):
    turns = [{"speaker": sp, "text": tx, "seq": i + 1} for i, (sp, tx) in enumerate(case["turns"])]
    since = case["new_from"]  # seq > since が「新」
    t0 = time.time()
    tri = await llm.triage(turns, case["cards"], since, case["searched"])
    dt = time.time() - t0
    qs, dups = dedupe_queries(tri.queries, case["searched"])  # 実際の処理と同じく、重複はコードで弾く
    searched = bool(qs)
    ok = searched == (case["expect"] == "search")
    if ok and searched and case.get("query_has"):
        ok = all(any(w in q for q in qs) for w in case["query_has"])
    return ok, searched, qs, dups, dt, tri.usage


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--thinking", default="default")
    ap.add_argument("--runs", type=int, default=2)
    a = ap.parse_args()
    llm = AnthropicLLM("claude-haiku-5-5", triage_thinking=None if a.thinking == "default" else a.thinking)
    tot = ok_n = 0
    lat = []
    tok = 0
    print(f"判定の評価: 思考={a.thinking} / {len(CASES)}件 × {a.runs}回")
    for c in CASES:
        res = [await run_case(llm, c) for _ in range(a.runs)]
        n_ok = sum(r[0] for r in res)
        tot += len(res)
        ok_n += n_ok
        lat += [r[4] for r in res]
        tok += sum(r[5]["in"] + r[5]["out"] for r in res)
        mark = "OK " if n_ok == len(res) else ("NG " if n_ok == 0 else "△  ")
        print(f"  {mark}{c['name']:<26} 期待={'検索' if c['expect']=='search' else 'なし':<3} 結果={[r[2] for r in res]}")
    print(f"\n正解率 {ok_n}/{tot} = {ok_n/tot:.0%} / 1回の所要 平均{sum(lat)/len(lat):.1f}秒 / 合計 {tok:,}tok")


asyncio.run(main())
