// 入力(今はテキスト。将来は音声)は send() に発話を渡すだけ。表示はSSEのスナップショットを描くだけ。
const $ = (id) => document.getElementById(id);
const STATUS = { idle: "待機中", processing: "考え中…", updated: "更新済み", error: "エラー" };
const SPEAKER = { self: "自分", other: "相手", unknown: "不明" };

export async function send(text, speaker = "unknown") {
  await fetch("/api/utterance", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, speaker }),
  });
}

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  e.append(...children);
  return e;
}

function hostOf(u) {
  try { return new URL(u).hostname; } catch { return u; }
}

const opened = new Set(); // 開いている過去の場面(再描画で閉じないように覚える)

function cardEl(c) {
  const body = el("div", { className: "body" },
    el("h2", {}, c.title, el("span", { className: `conf ${c.confidence}`, textContent: c.confidence })),
    el("p", { textContent: c.summary }));
  if (c.url && /^https?:\/\//.test(c.url)) {
    body.append(el("a", { href: c.url, target: "_blank", rel: "noopener noreferrer", textContent: hostOf(c.url) }));
  }
  const card = el("div", { className: "card" }, body);
  if (c.image && /^https?:\/\//.test(c.image)) {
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
const es = new EventSource("/api/events");
es.onmessage = (e) => render(JSON.parse(e.data));

$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text) return;
  $("text").value = "";
  send(text, $("speaker").value);
});
$("reset").addEventListener("click", () => fetch("/api/reset", { method: "POST" }));

// ---- 音声入力 (Web Speech API) ----
// 認識結果を send() に渡すだけ。Chrome は Google、Safari は Apple の認識サービスに音声が送られる。
// Firefox は非対応。話者は区別できないので "unknown" で送る。
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const micBtn = $("mic");
const interim = $("interim");
let rec = null;
let wantListening = false;

function setInterim(text, isError = false) {
  interim.hidden = !text;
  interim.textContent = text;
  interim.className = isError ? "err" : "";
}

function setMic(on) {
  wantListening = on;
  micBtn.textContent = on ? "● 録音中" : "🎤 開始";
  micBtn.className = on ? "rec" : "ghost";
  if (!on) setInterim("");
}

function startRecognition() {
  rec = new SR();
  rec.lang = "ja-JP";
  rec.continuous = true;
  rec.interimResults = true;
  rec.onresult = (e) => {
    let pending = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const r = e.results[i];
      const text = r[0].transcript.trim();
      if (r.isFinal) { if (text) send(text, "unknown"); } else pending += text;
    }
    setInterim(pending ? `聞き取り中: ${pending}` : "");
  };
  rec.onerror = (e) => {
    if (e.error === "no-speech" || e.error === "aborted") return; // 無音での終了は普通に起きる
    const msg = {
      "not-allowed": "マイクが許可されていません (HTTPS または localhost で開き、許可してください)",
      "service-not-allowed": "このブラウザでは音声認識サービスが使えません",
      "network": "音声認識サービスに接続できません (このブラウザでは使えない可能性があります)",
      "audio-capture": "マイクが見つかりません",
    }[e.error] ?? `音声認識エラー: ${e.error}`;
    setMic(false);
    setInterim(msg, true);
  };
  // 一定時間の無音などでブラウザ側が止めるので、聞き続ける間は再開する
  rec.onend = () => { if (wantListening) setTimeout(() => wantListening && startRecognition(), 300); };
  rec.start();
}

if (!SR) {
  micBtn.disabled = true;
  micBtn.title = "このブラウザは音声認識に対応していません (Chrome か Safari を使ってください)";
} else {
  micBtn.addEventListener("click", () => {
    if (wantListening) { setMic(false); rec?.stop(); return; }
    setMic(true);
    startRecognition();
  });
}
