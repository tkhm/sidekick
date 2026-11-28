// 詳しい画面(開発・見返し用)。会話中に横目で見る表示は glance.js。
import { $, SPEAKER, el, hostOf, send, newConversation, subscribe, isHttpUrl } from "./common.js";
import { setupVoice } from "./voice.js";

const STATUS = { idle: "待機中", processing: "考え中…", updated: "更新済み", error: "エラー" };

const opened = new Set(); // 開いている過去の場面(再描画で閉じないように覚える)

function cardEl(c) {
  const body = el("div", { className: "body" },
    el("h2", {}, c.title, el("span", { className: `conf ${c.confidence}`, textContent: c.confidence })),
    el("p", { textContent: c.summary }));
  if (c.url && isHttpUrl(c.url)) {
    body.append(el("a", { href: c.url, target: "_blank", rel: "noopener noreferrer", textContent: hostOf(c.url) }));
  }
  const card = el("div", { className: "card" }, body);
  if (c.image && isHttpUrl(c.image)) {
    const img = el("img", { src: c.image, loading: "lazy", alt: "", referrerPolicy: "no-referrer" });
    img.onerror = () => img.remove();
    card.append(img);
  }
  return card;
}

function uttEl(u) {
  return el("div", { className: "utt" }, el("b", { textContent: `${SPEAKER[u.speaker]}: ` }), u.text);
}

// 1つの場面 = きっかけの発話 + その時の検索結果
function momentEl(m) {
  const box = el("div", { className: "moment" });
  if (m.utterances.length) box.append(el("div", { className: "utts" }, ...m.utterances.map(uttEl)));
  if (m.note) box.append(el("p", { className: "mnote", textContent: m.note }));
  box.append(...m.cards.map(cardEl));
  return box;
}

function render(s) {
  $("llm").textContent = s.llm ? `(${s.llm})` : "";
  const st = $("status");
  st.textContent = STATUS[s.status] ?? s.status;
  st.className = s.status;
  $("checking").textContent = s.checking?.length ? `確認中: ${s.checking.join(" / ")}` : "";
  $("error").textContent = s.error;

  const cur = s.moments.at(-1);
  $("topic").textContent = cur?.topic || s.topic;
  $("current").replaceChildren(cur
    ? momentEl(cur)
    : el("div", { id: "empty", textContent: "会話を入力すると、必要な情報がここに出ます" }));

  // まだ検索に反映されていない発話
  const pending = s.turns.filter((t) => t.seq > s.moment_seq);
  $("pending").replaceChildren(...(pending.length
    ? [el("div", { className: "ptitle", textContent: "聞き取り済み・反映待ち" }), ...pending.map(uttEl)]
    : []));

  // 過去の場面 (新しい順・折りたたみ)
  const past = s.moments.slice(0, -1).reverse();
  $("histTitle").hidden = !past.length;
  $("history").replaceChildren(...past.map((m) => {
    const first = m.utterances[0];
    const d = el("details", { className: "m", open: opened.has(m.id) },
      el("summary", {}, el("b", { textContent: m.topic || "(話題なし)" }),
        el("span", { textContent: first ? ` — ${first.text}` : "" })),
      momentEl(m));
    d.addEventListener("toggle", () => (d.open ? opened.add(m.id) : opened.delete(m.id)));
    return d;
  }));
}

// 内容はすべて textContent / プロパティ経由で描画する (Web由来の文字列を HTML として解釈しない)
subscribe(render);

$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text) return;
  $("text").value = "";
  send(text, $("speaker").value);
});
$("reset").addEventListener("click", newConversation);

const interim = $("interim");
const showInterim = (text, isError = false) => { interim.hidden = !text; interim.textContent = text; interim.className = isError ? "err" : ""; };
setupVoice({
  button: $("mic"),
  onText: (t, ms, opt) => send(t, "unknown", ms, opt),
  onInterim: (t) => showInterim(t ? `聞き取り中: ${t}` : ""),
  onError: (m) => showInterim(m, true),
});
