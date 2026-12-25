// 実機なしで共通部品を確かめる画面。寸法は目安で、実際の見え方は各機種のシミュレーターで確かめる。
import { rokidScreen, SCREENS } from "../common/layout.js";
import { errorText } from "../common/display.js";
import { pair } from "../common/pair.js";
import { createSidekick } from "../common/sidekick.js";
import { fileChunks, micChunks } from "./audio.js";
import { drawLens } from "./lens.js";

const $ = (id) => document.getElementById(id);
const STATE = { connecting: "音声認識に接続中", listening: "聞き取り中", stopped: "停止" };
const DEFAULTS = { serverUrl: "http://127.0.0.1:8000", sttProvider: "soniox", languages: ["ja"] };

const config = { ...DEFAULTS, ...(await fetch("../config.json").then((r) => (r.ok ? r.json() : {})).catch(() => ({}))) };
$("server").value = config.serverUrl;
$("token").value = sessionStorage.getItem("glassToken") ?? localStorage.getItem("glassToken") ?? "";

let app = null, source = null, startedAt = null, times = {};

const device = () => $("device").querySelector("input:checked").value;
const currentScreen = () => (device() === "rokid" ? rokidScreen(Number($("size").querySelector("select").value)) : SCREENS.even);

function draw({ lines }) {
  drawLens($("lens"), device(), currentScreen(), lines);
}

function mark(name) {
  if (startedAt == null || times[name] != null) return;
  times[name] = (performance.now() - startedAt) / 1000;
  $("timing").textContent = Object.entries(times).map(([k, v]) => `${k} ${v.toFixed(1)}秒`).join(" / ");
}

const rows = new Map(); // 発話の ID → 行
function logUtterance(text, { uid, provisional }) {
  mark(provisional ? "最初の暫定を送信" : "最初の確定を送信");
  let li = rows.get(uid);
  if (!li) { li = document.createElement("li"); rows.set(uid, li); $("log").append(li); }
  li.textContent = text;
  li.className = provisional ? "p" : "";
}

$("connect").addEventListener("submit", async (e) => {
  e.preventDefault();
  await halt();
  await app?.close();
  sessionStorage.setItem("glassToken", $("token").value);
  app = createSidekick({
    config: { ...config, serverUrl: $("server").value },
    token: $("token").value,
    screen: currentScreen(),
    onFrame(f) {
      $("link").textContent = f.notice || "接続済み";
      draw(f);
      if (f.lines.some((l) => l.role === "body")) mark("最初のカード");
    },
    onInterim(t) { $("interim").textContent = t; if (t) mark("最初の文字"); },
    onUtterance: logUtterance,
    onListening(s) { $("state").textContent = STATE[s]; if (s === "stopped") halt(); },
  });
  for (const x of document.querySelectorAll("[disabled]")) x.disabled = false;
});

$("pair").addEventListener("click", async () => {
  $("pair").disabled = true;
  try {
    const serverUrl = $("server").value;
    const token = await pair({
      serverUrl,
      onCode(code) {
        draw({ lines: [{ role: "body", text: `登録コード ${code}` }, { role: "status", text: "登録ページでコードを入力" }] });
        $("link").textContent = `登録ページ(${serverUrl.replace(/\/+$/, "")}/glass/join)で ${code} を入力`;
      },
    });
    localStorage.setItem("glassToken", token); // 登録した端末として、次からも使う
    $("token").value = token;
    $("connect").requestSubmit();
  } catch (e) {
    $("link").textContent = e.status === 404 ? "このサーバーでは使えない。トークンを入れて接続する" : errorText(e.code);
  }
  $("pair").disabled = false;
});

async function listen(open) {
  await halt();
  await app.stop();
  times = {};
  $("timing").textContent = "計測中";
  app.start();
  try {
    source = await open((pcm) => { startedAt ??= performance.now(); app.sendAudio(pcm); }, () => app.stop());
  } catch (e) {
    await app.stop();
    $("state").textContent = `音声を開けません (${e.name})`;
  }
}

async function halt() { // 音声の入力元だけを止める
  const s = source;
  source = null;
  startedAt = null;
  await s?.close();
}

$("mic").addEventListener("click", () => listen(micChunks));
$("file").addEventListener("change", (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (f) listen((onChunk, onEnd) => fileChunks(f, onChunk, onEnd));
});
$("stop").addEventListener("click", async () => { await halt(); await app.stop(); });
$("reset").addEventListener("click", () => { rows.clear(); $("log").replaceChildren(); app.newConversation(); });
$("typed").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("text").value.trim();
  if (!text) return;
  $("text").value = "";
  logUtterance(text, { uid: `typed-${performance.now()}`, provisional: false });
  app.sendText(text).catch((err) => { $("link").textContent = err.message; });
});
function showDevice() {
  $("size").hidden = device() !== "rokid";
  $("fixed").hidden = device() !== "even";
  app ? app.setScreen(currentScreen()) : draw({ lines: [] });
}
$("device").addEventListener("change", showDevice);
showDevice();
