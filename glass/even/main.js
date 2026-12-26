// Even Realities アプリの WebView で開くページ。SDK とスマホ側の画面を、グラスのアプリ(app.js)につなぐ。
// sdk.js と config.js は、build.mjs が作る。
import { createEvenApp } from "./app.js";
import { config } from "./config.js";
import { createHistory } from "./history.js";
import { renderHistory } from "./history-view.js";
import { waitForEvenAppBridge } from "./sdk.js";

const TOKEN_KEY = "glassToken", HISTORY_KEY = "cardHistory";
const $ = (id) => document.getElementById(id);

const bridge = await waitForEvenAppBridge();
const saveToken = (token) => bridge.setLocalStorage(TOKEN_KEY, token);
// 保存先は SDK のものを使う。ブラウザの localStorage は、開くたびに場所(ポート)が変わりうるので残らない
const history = createHistory({
  load: () => bridge.getLocalStorage(HISTORY_KEY),
  save: (text) => bridge.setLocalStorage(HISTORY_KEY, text),
  onChange(talks) {
    renderHistory($("talks"), talks);
    $("empty").hidden = talks.length > 0;
    $("clear").hidden = !talks.length;
    $("unsaved").hidden = true;
  },
  onSaveError() { $("unsaved").hidden = false; },
});
const app = createEvenApp({
  bridge, config, saveToken,
  onCards: history.add,
  onNewConversation: history.newTalk,
  onState(text) { $("state").textContent = text; },
  onMode(mode) {
    $("controls").hidden = mode !== "connected";
    $("pairing").hidden = mode !== "pairing";
    $("manual").open = mode === "token";
  },
});
document.addEventListener("visibilitychange", app.checkMic);

$("toggle").addEventListener("click", app.toggle);
$("reset").addEventListener("click", app.newConversation);
$("setup").addEventListener("submit", async (e) => {
  e.preventDefault();
  const token = $("token").value.trim();
  $("token").value = "";
  await saveToken(token);
  await app.connect(token);
});

// 押しまちがいで消えないように、2回押させる
let armed = 0;
function disarm() { clearTimeout(armed); armed = 0; $("clear").textContent = "全部消す"; }
$("clear").addEventListener("click", () => {
  if (armed) { disarm(); history.clear(); return; }
  $("clear").textContent = "もう一度押すと、全部消えます";
  armed = setTimeout(disarm, 4000);
});

await app.open();
await history.open();
// 開発用: start.mjs は、トークンを URL の # のあとに付けて開く(# のあとは、サーバーに送られない)
const given = new URLSearchParams(location.hash.slice(1)).get("token");
const token = given || (await bridge.getLocalStorage(TOKEN_KEY));
if (given) await saveToken(given);
await (token ? app.connect(token) : app.register());
