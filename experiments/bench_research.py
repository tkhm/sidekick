"""調査(research)の設定比較。同じ検索語で、思考の有無などを変えて、所要・出力量・カードを見る。

使い方: uv run python experiments/bench_research.py [--runs 2]
費用: 1回 約0.01〜0.02ドル(検索を伴う)。
"""
import argparse
import asyncio
import statistics as st
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sidekick.llm import AnthropicLLM  # noqa: E402

CASES = [
    ([("other", "昨日シタールに行ってきたんだよ")], ["シタール 店 日本"], {"シタール 店 日本": "どんな店か"}),
    ([("other", "いちごミルクフェア、おいしそうだよね"), ("self", "横浜周辺でどっかあったら行きたいね")], ["カフェ・ルーナ 横浜 店舗"], {"カフェ・ルーナ 横浜 店舗": "神奈川県内の店舗(場所・最寄り駅)"}),
    ([("self", "風邪のあと、どのくらいあけて運動を再開していいんだっけ？")], ["風邪 運動 再開 適切な時期 日本"], {"風邪 運動 再開 適切な時期 日本": "推奨される時期(日本の見解)"}),
]


async def one(llm, case):
    turns = [{"speaker": sp, "text": tx, "seq": i + 1} for i, (sp, tx) in enumerate(case[0])]
    marks = []
    t0 = time.time()
    a = await llm.research(turns, [], case[1], 0, lambda n, **k: marks.append((time.time() - t0, n)), case[2])
    return time.time() - t0, a


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=2)
    args = ap.parse_args()
    for label, think in (("思考あり(既定)", None), ("思考なし", "disabled")):
        llm = AnthropicLLM("claude-haiku-5-5", research_thinking=think)
        ts, outs, ncards, nsrch = [], [], [], []
        sample = []
        for _ in range(args.runs):
            for c in CASES:
                t, a = await one(llm, c)
                ts.append(t); outs.append(a.usage["out"]); ncards.append(len(a.cards)); nsrch.append(a.usage["searches"])
                sample.append(a.cards)
        print(f"\n=== 調査: {label} ({len(ts)}回) ===")
        print(f"所要 平均{st.mean(ts):.1f}秒 / 出力 平均{st.mean(outs):.0f}tok / カード 平均{st.mean(ncards):.1f}枚 / 検索 平均{st.mean(nsrch):.1f}回 / カード0枚 {sum(1 for n in ncards if n == 0)}回")
        for cards in sample[-3:]:
            for c in cards:
                print(f"   - [{c.confidence}] {c.title} | {c.summary}")
            print("   --")


asyncio.run(main())
