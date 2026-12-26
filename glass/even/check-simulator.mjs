// 公式シミュレーターで、音声の入力からカードの表示までを自動で確かめる(費用なし)。実行: npm run check
//
// 本物: アプリ、Even Hub SDK、シミュレーター、マイクの入力、Sidekick のサーバー(モック)
// 偽物: コードでの登録の応答と、音声認識。届いた音声の量に合わせて、決まった文字を返す
// 画面は dist/check/*.png に残す。
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createServer, request } from "node:http";
import { join } from "node:path";
import { inflateSync } from "node:zlib";
import { WebSocketServer } from "ws";
import { PROVIDERS } from "../common/stt.js";
import { build } from "./build.mjs";
import { headless, serve, simulator, virtualDisplay } from "./serve.mjs";

const HERE = import.meta.dirname, OUT = join(HERE, "dist/check");
const PORT = { app: 5274, api: 8274, sidekick: 8275, automation: 9874 };
const TOKEN = "check-token-check-token-check", CODE = "BCDF-2345";
const WORDS = "このあいだ話していたスタールに、今度の週末に行ってみようと思うんだけど";
const BYTES_PER_CHAR = 3200; // 100 ms に1文字
const LONG = "価格は季節と曜日で大きく変わり、平日の夕方は比較的空いている。予約は前日の昼まで変更でき、当日は電話で受け付ける。雨の日は席を選べる。"; // 65字
const CARDS = ["平日の夕方が狙い目", "予約は前日まで無料", "駅から歩いて約8分"].map((title, i) => ({ id: `c${i}`, title, summary: LONG, url: `https://www.example.com/${i}`, confidence: "medium" }));

const wait = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function until(what, test, ms = 20000) {
  for (const end = Date.now() + ms; Date.now() < end; await wait(200)) {
    const v = await Promise.resolve().then(test).catch(() => null);
    if (v) return v;
  }
  throw new Error(`時間切れ: ${what}`);
}

const heard = { bytes: 0, peak: 0, sockets: 0, utterances: [], resets: 0, spoken: false, cardAt: null };
const pairs = { started: 0, joined: false }; // コードでの登録(本物は Worker 版だけにある)
let fixedView = null; // 入れると、サーバーの代わりにこの状態を配信する
const streams = new Set();

// グラス用の入口。一時キーだけ偽物を返し、ほかはモックのサーバーに渡す
const api = createServer((req, res) => {
  const cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "authorization, content-type" };
  if (req.url.endsWith("/stt-key") && req.method === "POST") {
    res.writeHead(200, { ...cors, "content-type": "application/json" });
    return res.end(JSON.stringify({ provider: "soniox", api_key: "check" }));
  }
  if (req.url.endsWith("/pair") && req.method !== "OPTIONS") {
    if (req.method === "POST") pairs.started += 1;
    res.writeHead(200, { ...cors, "content-type": "application/json" });
    return res.end(JSON.stringify(req.method === "POST" ? { token: TOKEN, code: CODE } : { state: pairs.joined ? "ready" : "waiting" }));
  }
  if (req.url.endsWith("/reset") && req.method === "POST") heard.resets += 1;
  if (req.url.endsWith("/events") && req.method === "GET") {
    streams.add(res);
    res.on("close", () => streams.delete(res));
    if (fixedView) {
      res.writeHead(200, { ...cors, "content-type": "text/event-stream" });
      return res.write(`data: ${JSON.stringify(fixedView)}\n\n`);
    }
  }
  const up = request({ port: PORT.sidekick, host: "127.0.0.1", path: req.url, method: req.method, headers: req.headers }, (r) => {
    res.writeHead(r.statusCode, r.headers);
    if (req.url.endsWith("/events")) r.on("data", (d) => { if (d.includes("カレー店")) heard.cardAt ??= Date.now(); });
    r.pipe(res);
  });
  up.on("error", () => res.destroy());
  res.on("close", () => up.destroy());
  if (req.url.endsWith("/utterance")) req.on("data", (d) => heard.utterances.push(JSON.parse(d)));
  req.pipe(up);
});

const stt = new WebSocketServer({ server: api });
stt.on("connection", (ws) => {
  heard.sockets += 1;
  let got = 0;
  ws.on("message", (data, binary) => {
    if (!binary) return data.length ? null : ws.send(JSON.stringify({ tokens: [], finished: true }));
    got += data.length;
    heard.bytes += data.length;
    for (let i = 0; i + 1 < data.length; i += 2) heard.peak = Math.max(heard.peak, Math.abs(data.readInt16LE(i)));
    if (heard.spoken) return;
    const n = Math.floor(got / BYTES_PER_CHAR);
    heard.spoken = n > WORDS.length;
    const tokens = heard.spoken ? [{ text: WORDS, is_final: true }, { text: "<end>", is_final: true }] : [{ text: WORDS.slice(0, n), is_final: false }];
    ws.send(JSON.stringify({ tokens }));
  });
});

const sim = (path, options) => fetch(`http://127.0.0.1:${PORT.automation}/api/${path}`, options);
async function press(action) {
  await sim("input", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action }) });
  await wait(500);
}
async function shot(name) {
  const png = Buffer.from(await (await sim("screenshot/glasses")).arrayBuffer());
  await writeFile(join(OUT, `${name}.png`), png);
  return png;
}
/** カードの領域(上の9行)のうち、文字のある行の数。画面は 576×288、8 bit の RGBA。 */
function litLines(png) {
  const parts = [];
  for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) {
    if (png.toString("latin1", at + 4, at + 8) === "IDAT") parts.push(png.subarray(at + 8, at + 8 + png.readUInt32BE(at)));
  }
  const raw = inflateSync(Buffer.concat(parts)), stride = 576 * 4, lit = new Set();
  let prev = Buffer.alloc(stride);
  for (let y = 0; y < 252; y++) {
    const filter = raw[y * (stride + 1)], row = Buffer.from(raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1)));
    for (let i = 0; i < stride; i++) {
      const a = i >= 4 ? row[i - 4] : 0, b = prev[i], c = i >= 4 ? prev[i - 4] : 0, p = a + b - c;
      const [pa, pb, pc] = [p - a, p - b, p - c].map(Math.abs);
      row[i] += [0, a, b, (a + b) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? b : c][filter];
      if (i % 4 === 3 && row[i] && row[i - 2] > 100) lit.add(Math.floor((y - 9) / 27)); // 緑で、透明でない点
    }
    prev = row;
  }
  return lit.size;
}

const settled = async () => { let a = await shot("tmp"), b; for (;;) { await wait(400); b = await shot("tmp"); if (a.equals(b)) return b; a = b; } };

const children = [];
let screen = null;
try {
  await mkdir(OUT, { recursive: true });
  await new Promise((ok) => api.listen(PORT.api, "127.0.0.1", ok));
  const { app } = await build({ config: { serverUrl: `http://127.0.0.1:${PORT.api}`, sttProvider: "soniox", languages: ["ja"], evenPackageId: "com.example.sidekick" }, out: join(HERE, "dist/check-build") });
  const soniox = join(app, "common/soniox.js"), source = await readFile(soniox, "utf8");
  assert.ok(source.includes(PROVIDERS.soniox.url));
  await writeFile(soniox, source.replace(PROVIDERS.soniox.url, `ws://127.0.0.1:${PORT.api}`));
  const files = await serve(app, PORT.app);

  assert.ok(!(await fetch(`http://127.0.0.1:${PORT.sidekick}/`).catch(() => null)), `ポート ${PORT.sidekick} が使われている`);
  children.push(spawn("uv", ["run", "sidekick"], { cwd: join(HERE, "../.."), stdio: "ignore", detached: true,
    env: { ...process.env, SIDEKICK_PORT: PORT.sidekick, SIDEKICK_LLM: "mock", SIDEKICK_PRIVACY: "strict", GLASS_TOKEN: TOKEN } }));
  await until("サーバーの起動", () => fetch(`http://127.0.0.1:${PORT.sidekick}/`));
  if (headless) screen = await virtualDisplay();
  children.push(simulator([`http://127.0.0.1:${PORT.app}/even/index.html#token=no-longer-valid-token-000`, "--automation-port", String(PORT.automation), ...process.argv.slice(2)],
    { stdio: "ignore", detached: true, env: { ...process.env, ...(screen && { DISPLAY: screen.display }) } }));
  await until("シミュレーターの起動", async () => (await sim("ping")).ok);

  // 使えないトークンで開いたので、登録に移る。登録が済むと、そのまま聞き取りを始める
  await until("登録コードの表示", async () => pairs.started === 1 && litLines(await shot("0-pairing")) >= 2);
  pairs.joined = true;

  await until("音声が届く(届かなければ、マイクの設定を見る)", () => heard.bytes > 0);
  await shot("1-listening");
  const first = await until("確定した発話", () => heard.utterances.find((u) => !u.provisional));
  assert.equal(first.text, WORDS);
  await until("カードの表示", async () => litLines(await shot("2-card")) >= 2);
  const late = Date.now() - heard.cardAt;
  assert.ok(late < 2000, `サーバーが送ってから、カードが出るまで ${late} ms かかった`);
  console.log(`音声 ${(heard.bytes / 32000).toFixed(1)}秒分、最大の音量 ${heard.peak}(無音なら0に近い)。発話 ${heard.utterances.length}件。カードは、サーバーが送ってから ${late} ms 以内に表示`);

  const before = await settled();
  await press("click"); // 聞き取り中のタップでは、何も起きない
  assert.ok((await settled()).equals(before));

  // メニュー: 開く → 2つ目(停止・再開)
  await press("context_menu");
  await shot("3-menu");
  await press("down");
  await press("click");
  const { sockets } = heard;
  const bytes = await until("停止", async () => { const n = heard.bytes; await wait(1500); return n === heard.bytes && n; });
  await shot("4-stopped");
  await press("click"); // 止まっているときのタップで、再開する
  await until("再開", () => heard.bytes > bytes && heard.sockets > sockets);

  await press("context_menu");
  await press("click"); // 1つ目(新しい会話)
  await until("新しい会話", () => heard.resets === 1);

  // 長さが上限に近いカード3件が、1画面に収まるか
  fixedView = { status: "processing", error: "", topic: "", checking: ["混雑する時間"], moment: "m", cards: CARDS };
  for (const s of streams) s.destroy();
  await wait(2500);
  await settled();
  assert.equal(litLines(await shot("5-three-cards")), 9, "3件が9行に収まる");
  await writeFile(join(OUT, "5-phone.png"), Buffer.from(await (await sim("screenshot/webview")).arrayBuffer())); // スマホの画面のカードの記録
  await press("double_click");
  await shot("6-exit");
  files.close();
  console.log(`通った。画面は ${OUT} にある`);
} catch (e) {
  console.error(e.message);
  process.exitCode = 1;
} finally {
  for (const c of children) try { process.kill(-c.pid); } catch { /* 既に止まっている */ }
  screen?.close();
  process.exit();
}
