"""同じ会話を、Web 版の基準とグラス用の基準に渡して、出るカードを並べる。良し悪しは人が読んで決める。

使い方: uv run --env-file .env python experiments/eval_glass_cards.py [--only 名前の一部] [--thinking adaptive]
        uv run --env-file .env python experiments/eval_glass_cards.py --trace experiments/traces/<ファイル>.json [--every 6]
費用: 1会話あたり、検索2回分で約0.025ドル(既定の9会話で約0.2ドル)。--trace は実際の会話の文字を表示する。
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sidekick.glass_llm import GlassLLM  # noqa: E402
from sidekick.llm import CONTEXT_TURNS, AnthropicLLM  # noqa: E402

CASES = Path(__file__).parent / "eval" / "glass_cases.json"
PRICE_IN, PRICE_OUT, PRICE_SEARCH = 0.10 / 1e6, 0.50 / 1e6, 0.01  # Haiku 5.5 と Web 検索(2026-12 時点、ドル)


def from_trace(path: str, every: int) -> list[dict]:
    """確定した発話を every 件ごとに区切り、その時点までの会話を1件とする。"""
    utts = {}
    for e in json.loads(Path(path).read_text())["trace"]:
        if e["type"] == "utt" and e.get("text"):
            utts[e.get("uid") or e["seq"]] = [e.get("speaker", "unknown"), e["text"], e.get("provisional")]
    turns = [[sp, tx] for sp, tx, prov in utts.values() if not prov]
    return [{"name": f"発話 {i - every + 1}〜{i}", "turns": turns[max(0, i - CONTEXT_TURNS):i], "new": every} for i in range(every, len(turns) + 1, every)]


async def run(llm, case: dict) -> tuple[float, float, list[str], list]:
    turns = [{"speaker": sp, "text": tx, "seq": i + 1} for i, (sp, tx) in enumerate(case["turns"])]
    since = max(0, len(turns) - case.get("new", len(turns)))
    t0 = time.monotonic()
    t = await llm.triage(turns, [], since, [])
    usages, cards = [t.usage], []
    if t.queries:
        a = await llm.research(turns, [], t.queries, since, None, t.wants)
        usages.append(a.usage)
        cards = a.cards
    cost = sum(u["in"] * PRICE_IN + u["out"] * PRICE_OUT + u["searches"] * PRICE_SEARCH for u in usages)
    return time.monotonic() - t0, cost, t.queries, cards


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--trace")
    ap.add_argument("--every", type=int, default=6)
    ap.add_argument("--thinking", choices=("disabled", "adaptive"), default="disabled")
    a = ap.parse_args()
    cases = from_trace(a.trace, a.every) if a.trace else json.loads(CASES.read_text())
    web = AnthropicLLM("claude-haiku-5-5", triage_thinking=a.thinking, research_thinking=a.thinking)
    total = {"Web 版": [], "グラス用": []}
    for c in (c for c in cases if a.only in c["name"]):
        print(f"\n## {c['name']}")
        for _, text in c["turns"]:
            print(f"  > {text}")
        results = await asyncio.gather(run(web, c), run(GlassLLM(web), c))  # GlassLLM は会話ごとに作り直し、検索の間隔の制限を持ち越さない
        for label, (sec, cost, queries, cards) in zip(total, results):
            total[label].append((sec, cost, len(cards)))
            wrong = " ← 出さないのが正解" if c.get("expect") == "none" and queries else ""
            print(f"\n[{label}] {sec:.1f}秒 {cost:.4f}ドル 検索語: {' / '.join(queries) or 'なし'}{wrong}")
            for k in cards:
                print(f"  - {k.title}{'(仮)' if k.confidence == 'low' else ''}  [{getattr(k, 'kind', '-')}] {len(k.title)}字+{len(k.summary)}字\n    {k.summary}")
    print()
    for label, rows in total.items():
        if rows:
            n = len(rows)
            print(f"{label}: 平均 {sum(r[0] for r in rows) / n:.1f}秒、合計 {sum(r[1] for r in rows):.3f}ドル、カード {sum(r[2] for r in rows)}枚")


asyncio.run(main())
