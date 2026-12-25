// Even Realities アプリの WebView で開くページ。SDK とスマホ側の画面を、グラスのアプリ(app.js)につなぐ。
// sdk.js と config.js は、build.mjs が作る。
import { createEvenApp } from "./app.js";
import { config } from "./config.js";
import { waitForEvenAppBridge } from "./sdk.js";

const TOKEN_KEY = "glassToken";
const $ = (id) => document.getElementById(id);

const bridge = await waitForEvenAppBridge();
const app = createEvenApp({ bridge, config, onState: (text) => { $("state").textContent = text; } });
document.addEventListener("visibilitychange", app.checkMic);

$("toggle").addEventListener("click", app.toggle);
$("reset").addEventListener("click", app.newConversation);
$("setup").addEventListener("submit", async (e) => {
  e.preventDefault();
  await connect($("token").value.trim());
});

async function connect(token) {
  await bridge.setLocalStorage(TOKEN_KEY, token);
  $("token").value = "";
  $("controls").hidden = false;
  await app.connect(token);
}

await app.open();
// 開発用: start.mjs は、トークンを URL の # のあとに付けて開く(# のあとは、サーバーに送られない)
const given = new URLSearchParams(location.hash.slice(1)).get("token");
const token = given || (await bridge.getLocalStorage(TOKEN_KEY));
if (token) await connect(token);
