// 会話中に横目で見る画面。見出しと一言だけを大きく出し、詳細はタップで開く。
// 状態の全体(スナップショット)を受けて描き直す。内容はすべて textContent/プロパティで描画する。
import { $, el, hostOf, send, newConversation, subscribe, isHttpUrl } from "./common.js";
import { setupVoice } from "./voice.js";

const SHOW = 3; // 見せるカードの数(サーバーも最大3件)。それを超えたら「ほか n 件」
const seen = new Set(); // 一度見せたカードの見出し(新しいものだけ強調する)
let showAll = false;
let voiceError = "";
let last = null;

const short = (t, n = 34) => (t.length > n ? t.slice(0, n) + "…" : t);

// カードの情報は、すべて見えている状態で出す(タップしないと見えない情報は持たない)。
// 出典のURLは行を使わず、カード全体をリンクにする。小さな ↗ があり、ホバーすると URL が分かる。タップでその先へ移動する。
function cardEl(c, isNew) {
  const linked = isHttpUrl(c.url);
  const title = el("div", { className: "ct" }, c.title,
    c.confidence === "low" ? el("span", { className: "tag", textContent: "仮" }) : "",
    linked ? el("span", { className: "go", textContent: "↗", "aria-hidden": "true" }) : "");
  const body = el("div", { className: "body" }, title, el("div", { className: "cg", textContent: c.summary }));
  const card = el(linked ? "a" : "article", { className: `card${isNew ? " new" : ""}` }, body);
  if (linked) {
    Object.assign(card, { href: c.url, target: "_blank", rel: "noopener noreferrer", title: `${hostOf(c.url)} — ${c.url}` });
    card.setAttribute("aria-label", `${c.title}。出典: ${hostOf(c.url)}`);
  }
  if (isHttpUrl(c.image)) {
    const img = el("img", { src: c.image, loading: "lazy", alt: "", referrerPolicy: "no-referrer" });
    img.onerror = () => img.remove();
    card.append(img);
  }
  return card;
}

function render(s) {
  last = s;
  if (!s.moments.length) { seen.clear(); showAll = false; } // 新しい会話
  $("dot").className = s.status;
  const cur = s.moments.at(-1);
  // 調べている語は、文字を増やさず、ヘッダーの1か所に「⌕ 語」だけを薄く出す。無ければ話題を出す
  const busy = s.status === "processing" && s.checking?.length;
  $("topic").textContent = busy ? `⌕ ${short(s.checking.join(" · "), 22)}` : cur?.topic || s.topic || "";
  $("topic").classList.toggle("busy", !!busy);
  $("msg").textContent = voiceError || (linkLost ? "接続が切れました" : s.error);

  // 最新の場面のカード
  const cards = cur?.cards ?? [];
  const limit = showAll || cards.length <= SHOW + 1 ? cards.length : SHOW;
  const shown = cards.slice(0, limit);
  const nodes = shown.map((c) => cardEl(c, !seen.has(c.title)));
  cards.forEach((c) => seen.add(c.title));
  if (cards.length > SHOW + 1) {
    nodes.push(el("button", { id: "more", className: "ic", textContent: showAll ? "閉じる" : `ほか ${cards.length - SHOW} 件`,
      onclick: () => { showAll = !showAll; render(last); } }));
  }
  if (!nodes.length) nodes.push(el("div", { id: "empty" }));
  $("cards").replaceChildren(...nodes);

  // 今の会話の、前の結果(折りたたみ)
  const past = s.moments.slice(0, -1).reverse();
  $("past").hidden = !past.length;
  $("pastsum").textContent = `前の結果 (${past.length})`;
  $("pastlist").replaceChildren(...past.map((m) => el("details", {},
    el("summary", {}, el("b", { textContent: m.topic || "(話題なし)" }),
      el("span", { textContent: m.cards[0] ? ` — ${short(m.cards[0].summary, 40)}` : "" })),
    el("div", { className: "pbody" },
      ...m.utterances.slice(0, 3).map((u) => el("div", { className: "pu", textContent: `「${short(u.text, 40)}」` })),
      ...m.cards.map((c) => el("div", { className: "pc" },
        el("div", { className: "pct", textContent: c.title }),
        el("div", { className: "pcg", textContent: c.summary })))))));
}

let linkLost = false;
const conn = subscribe(render, (ok) => {
  linkLost = !ok;
  $("reconnect").hidden = ok;
  if (last) render(last);
});
$("reconnect").addEventListener("click", () => conn.reconnect());

// ---- 入力 ----
let wakeLock = null;
async function keepAwake(on) { // 聞き取り中は画面を消さない(対応する端末だけ)
  try {
    if (on && !wakeLock) wakeLock = await navigator.wakeLock?.request("screen");
    if (!on && wakeLock) { await wakeLock.release(); wakeLock = null; }
  } catch { wakeLock = null; }
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && $("mic").classList.contains("rec")) { wakeLock = null; keepAwake(true); } });

setupVoice({
  button: $("mic"),
  labels: { on: "● 録音中", off: "🎤" },
  onText: (t, ms, opt) => send(t, "unknown", ms, opt),
  onError: (m) => { voiceError = m; if (last) render(last); },
  onState: (on) => keepAwake(on),
});

$("kb").addEventListener("click", () => {
  const f = $("kbform");
  f.hidden = !f.hidden;
  if (!f.hidden) $("text").focus();
});
$("kbform").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text) return;
  $("text").value = "";
  send(text, $("speaker").value);
});
$("newconv").addEventListener("click", newConversation);
