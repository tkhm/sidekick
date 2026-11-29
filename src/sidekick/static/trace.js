// 処理の流れの可視化(デバッグ用)。/api/trace の記録から、時間軸と表を描く。
// 内容はすべて textContent / 属性で組み立てる (innerHTML は使わない)。
import { $, el } from "./common.js";

const NS = "http://www.w3.org/2000/svg";
const S = (tag, attrs = {}, ...kids) => {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  e.append(...kids);
  return e;
};
const T = (x, y, text, cls = "", anchor = "start") => S("text", { x, y, class: cls, "text-anchor": anchor }, text);

// 段階の表示名。各解析は「前の記録点から、この記録点まで」を、この名前の段階として数える。
const STAGES = {
  wait: ["まとめ待ち", "連続する発話をひとまとめにするための待ち(約0.5秒)"],
  triage_end: ["調べるか判断", "検索なしの短い判定: いま調べる必要があるか、検索語は何か(重複は、ここのあとコードで弾く)"],
  first_byte: ["応答待ち", "Claude への接続と、最初の応答が届くまで"],
  search_begin: ["検索を決める", "モデルが、検索を使うと決めるまで"],
  search_query: ["検索語を出す", "検索語を生成する"],
  search_result: ["検索の実行", "Anthropic 側で、実際に Web 検索をして結果が戻るまで"],
  answer_start: ["結果を読む", "検索結果を読み、回答を書き始めるまで"],
  end: ["カードを書く", "カード案(JSON)を書き終えるまで"],
  img: ["画像取得", "カード表示のあと、サムネイルを取得する(表示は待たない)"],
};
const OUTCOME = { no_search: ["調べず(判定)", "dim"], triage_failed: ["判定の失敗", "bad"], duplicate: ["重複で省略", "dim"], no_new_cards: ["新しい情報なし", "dim"], applied: ["反映", "ok"], no_update: ["更新なし", "dim"], dropped: ["破棄(古い結果)", "dim"], error: ["エラー", "bad"], cancelled: ["中止", "dim"] };
const f1 = (x) => (Math.round(x * 10) / 10).toFixed(1);

$("legend").replaceChildren(...["wait", "triage_end", "first_byte", "search_begin", "search_result", "answer_start", "end", "img"].map((k) => {
  const i = el("i"); i.style.background = `var(--s-${{ wait: "wait", triage_end: "think", first_byte: "conn", search_begin: "think", search_result: "search", answer_start: "read", end: "write", img: "img" }[k]})`;
  return el("span", { title: STAGES[k][1] }, i, STAGES[k][0]);
}));

async function load() {
  const r = await fetch("/api/trace");
  return r.json();
}

function pick(events, all) {
  let start = 0;
  if (!all) for (let i = events.length - 1; i >= 0; i--) if (events[i].type === "reset") { start = i + 1; break; }
  return events.slice(start).filter((e) => e.type !== "reset");
}

function stagesOf(run) {
  // [{key, t0, t1}] を作る
  const out = [];
  if (run.t_wait && run.t_start > run.t_wait) out.push({ key: "wait", t0: run.t_wait, t1: run.t_start });
  let prev = run.t_start;
  for (const m of run.marks) {
    if (m.name === "end" || !STAGES[m.name]) continue;
    out.push({ key: m.name, t0: prev, t1: m.t, query: m.query });
    prev = m.t;
  }
  if (run.t_end) out.push({ key: "end", t0: prev, t1: run.t_end });
  return out;
}

function render(data, all) {
  const events = pick(data.events, all);
  const utts = events.filter((e) => e.type === "utt");
  const runs = events.filter((e) => e.type === "run");
  if (!events.length) {
    $("chart").replaceChildren(el("p", { textContent: "まだ記録がありません。会話ビューで発話を入れてから、更新してください。" }));
    for (const id of ["stages", "utts", "runs"]) $(id).replaceChildren();
    $("range").textContent = "";
    return;
  }

  const t0 = Math.min(...utts.map((u) => u.t - (u.heard_ms ?? 0) / 1000), ...runs.map((r) => r.t_wait || r.t_start));
  const ends = [...utts.map((u) => u.t), ...runs.flatMap((r) => [r.t_end, r.t_applied, r.t_images, r.t_start])].filter(Boolean);
  const tmax = Math.max(...ends, runs.some((r) => r.status === "running") ? data.now : 0);
  const dur = Math.max(tmax - t0, 1);
  const pps = Math.min(80, Math.max(10, 880 / dur));
  const X0 = 170, W = X0 + dur * pps + 230;
  const x = (t) => X0 + (t - t0) * pps;
  const rowH = 34, top = 74;
  const H = top + runs.length * rowH + 24;
  $("range").textContent = `発話 ${utts.length} 件 / 解析 ${runs.length} 回 / 全体 ${f1(dur)} 秒`;

  const svg = S("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "発話と解析の時間軸" });
  // 軸
  const step = dur > 60 ? 10 : dur > 25 ? 5 : 2;
  for (let s = 0; s <= dur + 0.01; s += step) {
    svg.append(S("line", { x1: x(t0 + s), x2: x(t0 + s), y1: 30, y2: H - 10, class: "ax" }), T(x(t0 + s), 24, `${s}秒`, "m", "middle"));
  }
  // 発話の行
  svg.append(T(8, 56, "発話", ""));
  for (const u of utts) {
    if (u.heard_ms) svg.append(S("rect", { x: x(u.t - u.heard_ms / 1000), y: 46, width: Math.max(2, (u.heard_ms / 1000) * pps), height: 12, rx: 3, class: "seg heard" }, S("title", {}, `聞き取り〜確定 ${f1(u.heard_ms / 1000)}秒`)));
    svg.append(S("line", { x1: x(u.t), x2: x(u.t), y1: 62, y2: H - 10, class: "utl" }));
    const prov = u.provisional, conf = u.confirm;
    svg.append(S("circle", { cx: x(u.t), cy: 52, r: prov ? 6 : conf ? 4 : 8, fill: conf ? "var(--mut)" : "var(--card)", stroke: "var(--fg)", ...(prov ? { "stroke-dasharray": "2 2" } : {}) },
      S("title", {}, `${prov ? "暫定" : conf ? "確定(暫定のまま)" : "確定"} 発話${u.seq}: ${u.text}`)));
    if (!prov && !conf) svg.append(T(x(u.t), 56, u.seq, "", "middle"));
  }
  // 解析の行
  runs.forEach((r, i) => {
    const y = top + i * rowH, h = 20;
    const g = S("g", { class: r.outcome === "dropped" ? "dropped" : "" });
    svg.append(T(8, y + 14, `解析 #${i + 1}  (発話${r.since + 1}〜${r.upto})`, ""));
    for (const sg of stagesOf(r)) {
      const [label] = STAGES[sg.key];
      g.append(S("rect", { x: x(sg.t0), y, width: Math.max(1.5, (sg.t1 - sg.t0) * pps), height: h, rx: 2, class: `seg ${sg.key}` },
        S("title", {}, `${label}: ${f1(sg.t1 - sg.t0)}秒${sg.query ? `  検索語: ${sg.query}` : ""}`)));
    }
    if (r.t_applied && r.t_images) g.append(S("rect", { x: x(r.t_applied), y: y + 6, width: Math.max(1.5, (r.t_images - r.t_applied) * pps), height: h - 12, rx: 2, class: "seg img" }, S("title", {}, `画像取得: ${f1(r.t_images - r.t_applied)}秒`)));
    if (r.t_applied) g.append(S("path", { d: `M${x(r.t_applied)},${y - 3} l5,5 l-5,5 l-5,-5 z`, fill: "var(--fg)" }, S("title", {}, `反映 (発話${r.upto}まで)`)));
    if (r.outcome === "error") g.append(S("rect", { x: x(r.t_start), y, width: Math.max(2, ((r.t_end ?? data.now) - r.t_start) * pps), height: h, class: "errbar" }));
    svg.append(g);
    const end = Math.max(r.t_images ?? 0, r.t_end ?? data.now);
    const u = r.usage ?? {};
    const [olabel] = OUTCOME[r.outcome] ?? [r.status === "running" ? "実行中" : r.status];
    svg.append(T(x(end) + 8, y + 14, `${f1((r.t_end ?? data.now) - r.t_start)}秒 · 検索${u.searches ?? "?"}回 · ${olabel}`, "m"));
  });
  $("chart").replaceChildren(svg);

  // 段階ごとの平均 (反映した解析だけ)
  const done = runs.filter((r) => r.t_end && r.outcome !== "cancelled");
  const sum = {}; let n = 0;
  for (const r of done) {
    n++;
    for (const sg of stagesOf(r)) sum[sg.key] = (sum[sg.key] ?? 0) + (sg.t1 - sg.t0);
    if (r.t_applied && r.t_images) sum.img = (sum.img ?? 0) + (r.t_images - r.t_applied);
  }
  const total = Object.entries(sum).filter(([k]) => k !== "img" && k !== "wait").reduce((a, [, v]) => a + v, 0);
  $("stages").replaceChildren(
    el("tr", {}, ...["段階", "平均", "割合(Claude への1回の中)", "内容"].map((t) => el("th", { textContent: t }))),
    ...Object.keys(STAGES).filter((k) => sum[k]).map((k) => el("tr", {},
      el("td", { textContent: STAGES[k][0] }), el("td", { className: "num", textContent: `${f1(sum[k] / n)} 秒` }),
      el("td", { className: "num", textContent: k === "img" || k === "wait" ? "—" : `${Math.round((sum[k] / total) * 100)}%` }),
      el("td", { className: "dim", textContent: STAGES[k][1] }))));

  // 発話ごとの遅れ
  const applied = runs.filter((r) => r.t_applied).map((r, _i) => ({ r, n: runs.indexOf(r) + 1 }));
  $("utts").replaceChildren(
    el("tr", {}, ...["#", "時刻", "発話", "聞き取り〜確定", "反映まで", "反映した解析"].map((t) => el("th", { textContent: t }))),
    ...utts.map((u) => {
      const hit = applied.filter((a) => a.r.upto >= u.seq).sort((a, b) => a.r.t_applied - b.r.t_applied)[0];
      return el("tr", {},
        el("td", { className: "num", textContent: u.seq }), el("td", { className: "num", textContent: `+${f1(u.t - t0)}秒` }),
        el("td", { textContent: `${u.provisional ? "(暫定) " : u.confirm ? "(確定) " : ""}${u.speaker === "other" ? "相手" : u.speaker === "self" ? "自分" : "不明"}: ${u.text}` }),
        el("td", { className: "num dim", textContent: u.heard_ms != null ? `${f1(u.heard_ms / 1000)} 秒` : "—" }),
        el("td", { className: `num ${hit ? "" : "dim"}`, textContent: hit ? `${f1(hit.r.t_applied - u.t)} 秒` : "未反映" }),
        el("td", { className: "num dim", textContent: hit ? `#${hit.n}` : "" }));
    }));

  // 解析ごと
  $("runs").replaceChildren(
    el("tr", {}, ...["#", "対象", "開始", "所要", "検索語", "検索", "入力/出力 tok", "結果", "カード", "画像"].map((t) => el("th", { textContent: t }))),
    ...runs.map((r, i) => {
      const u = r.usage ?? {}, [olabel, ocls] = OUTCOME[r.outcome] ?? [r.status === "running" ? "実行中" : r.status, "dim"];
      const qs = r.marks.filter((m) => m.name === "search_query").map((m) => m.query).join(" / ");
      return el("tr", {},
        el("td", { className: "num", textContent: i + 1 }), el("td", { className: "num", textContent: `発話${r.since + 1}〜${r.upto}` }),
        el("td", { className: "num", textContent: `+${f1(r.t_start - t0)}秒` }), el("td", { className: "num", textContent: r.t_end ? `${f1(r.t_end - r.t_start)} 秒` : "実行中" }),
        el("td", { textContent: qs || "—" }), el("td", { className: "num", textContent: u.searches ?? "—" }),
        el("td", { className: "num", textContent: u.in != null ? `${u.in.toLocaleString()} / ${u.out.toLocaleString()}` : "—" }),
        el("td", { className: ocls, textContent: r.error ? `${olabel}: ${r.error}` : olabel }),
        el("td", { className: "num", textContent: r.cards ?? "—" }), el("td", { className: "num", textContent: r.images != null ? `${r.images}/${r.cards}` : "—" }));
    }));
}

$("save").addEventListener("click", async () => {
  const r = await fetch("/api/trace/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ label: $("label").value }) });
  $("saved").textContent = r.ok ? `保存しました: ${(await r.json()).path}` : "保存に失敗しました";
});

let timer = null;
async function refresh() { render(await load(), $("all").checked); }
$("reload").addEventListener("click", refresh);
$("all").addEventListener("change", refresh);
$("auto").addEventListener("change", () => { clearInterval(timer); if ($("auto").checked) timer = setInterval(refresh, 2000); });
refresh();
