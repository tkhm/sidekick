"""保存したトレースから、会話の文字を含まない集計を出す。

使い方: uv run python scripts/summarize_trace.py experiments/traces/<ファイル>.json
出力は会話の文字を含まないので、記録に貼れる。
"""
import collections
import json
import re
import sys

PRICE_SEARCH = 0.01  # 検索1回(ドル)
PRICE_IN, PRICE_OUT = 0.10 / 1e6, 0.50 / 1e6  # Haiku 5.5 の入力/出力トークン(ドル)


def main(path: str) -> None:
    d = json.load(open(path))
    trace = d["trace"]
    if "--all" not in sys.argv:  # 既定は、最後の「新しい会話(リセット)」以降だけ。サーバーが同じだと、前の試験が混ざるため
        for i in range(len(trace) - 1, -1, -1):
            if trace[i]["type"] == "reset":
                trace = trace[i + 1 :]
                break
    ev = [e for e in trace if e["type"] != "reset"]
    utt = [e for e in ev if e["type"] == "utt"]
    runs = [e for e in ev if e["type"] == "run"]
    if not ev:
        print("記録がありません")
        return
    t0 = min(e.get("t") or e["t_start"] for e in ev)
    t1 = max(e.get("t_end") or e.get("t") or 0 for e in ev)
    mins = max((t1 - t0) / 60, 1e-9)
    prov = sum(1 for u in utt if u.get("provisional"))
    conf = sum(1 for u in utt if u.get("confirm"))
    print(f"- ラベル: {d.get('label', '')} / git {d.get('git', '?')}")
    print(f"- 試験の長さ: {t1 - t0:.0f}秒({mins:.1f}分)")
    print(f"- 発話イベント: {len(utt)}件(暫定{prov}・確定で変化あり{len(utt) - prov - conf}・確定で変化なし{conf})")
    outc = collections.Counter(r.get("outcome") or r.get("status") for r in runs)
    print(f"- 解析: {len(runs)}回 {dict(outc)} → 1分あたり {len(runs) / mins:.1f}回")
    u = [r.get("usage") or {} for r in runs]
    s = sum(x.get("searches", 0) for x in u)
    tin, tout = sum(x.get("in", 0) for x in u), sum(x.get("out", 0) for x in u)
    cost = s * PRICE_SEARCH + tin * PRICE_IN + tout * PRICE_OUT
    print(f"- 検索: {s}回(検索した解析 {sum(1 for x in u if x.get('searches'))}回) / 入力{tin:,}tok・出力{tout:,}tok")
    print(f"- 費用の概算: 検索{s * PRICE_SEARCH:.2f}ドル + トークン{tin * PRICE_IN + tout * PRICE_OUT:.3f}ドル = {cost:.2f}ドル(1分あたり {cost / mins:.2f}ドル)")
    tot = [r["t_end"] - r["t_start"] for r in runs if r.get("t_end")]
    if tot:
        print(f"- 解析の所要: 平均{sum(tot) / len(tot):.1f}秒(最短{min(tot):.1f}・最長{max(tot):.1f})")
    # 遅れ: カードが出た(反映された)解析について。検索が不要な発話は反映されないので、全発話の平均は意味がない。
    ap = [r for r in runs if r.get("t_applied")]
    if ap:
        run_lag = [r["t_applied"] - r["t_start"] for r in ap]
        first = []
        for r in ap:
            ts = [x["t"] for x in utt if r["since"] < x["seq"] <= r["upto"]]
            if ts:
                first.append(r["t_applied"] - min(ts))
        print(f"- カードが出た解析 {len(ap)}回: 解析の開始→反映 平均{sum(run_lag) / len(run_lag):.1f}秒"
              + (f" / 解析に渡した最初の新しい発話→反映 平均{sum(first) / len(first):.1f}秒(最長{max(first):.1f})" if first else ""))
        print(f"- 最初のカードが出るまで: 最初の発話から {min(r['t_applied'] for r in ap) - t0:.0f}秒")
    else:
        print("- カードは1回も出ませんでした")
    qs = [m["query"] for r in runs for m in r["marks"] if m["name"] == "search_query"]
    words = collections.Counter(w for q in qs for w in set(re.split(r"\s+", q)) if w)
    top = [(w, n) for w, n in words.most_common(5) if n >= 3]
    print(f"- 検索語: {len(qs)}個。同じ語の多用: {top if top else 'なし'}")
    ms = d.get("moments", [])  # 場面は、保存した時点の会話の分だけ
    titles = [tuple(c["title"] for c in m["cards"]) for m in ms]
    chg = sum(1 for i in range(1, len(titles)) if titles[i] != titles[i - 1])
    print(f"- 画面の更新(場面): {len(ms)}回、カード構成が変わった回数 {chg}")


if __name__ == "__main__":
    main(sys.argv[1])
