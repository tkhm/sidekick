// Even G2 の接続部分のテスト(費用なし。SDK と通信は偽物)。シミュレーターでの確認は even/check-simulator.mjs。
import assert from "node:assert/strict";
import { test } from "node:test";
import { PROVIDERS } from "../common/stt.js";
import { createEvenApp } from "../even/app.js";
import { manifest } from "../even/build.mjs";
import { openXhrEvents } from "../even/events.js";

const tick = (ms = 0) => new Promise((ok) => setTimeout(ok, ms));
const CLICK = { sysEvent: { eventSource: 1 } }; // 0(タップ)の eventType は、省かれて届く
const menu = (itemID) => ({ menuItemClickEvent: { itemID } });

class FakeSocket extends EventTarget {
  static all = [];
  constructor() { super(); this.sent = []; FakeSocket.all.push(this); setTimeout(() => this.dispatchEvent(new Event("open"))); }
  send(x) {
    this.sent.push(x);
    if (x === "") this.dispatchEvent(Object.assign(new Event("message"), { data: '{"tokens":[],"finished":true}' }));
  }
  close() {}
}

async function setup({ mic = true } = {}) {
  FakeSocket.all = [];
  const clock = { t: 0 }, calls = [], posts = [], text = {};
  let emit, push, opened = 0;
  const bridge = {
    onEvenHubEvent(f) { emit = f; },
    async createStartUpPageContainer(p) { calls.push("create"); for (const c of p.textObject) text[c.containerName] = c.content; return 0; },
    async rebuildPageContainer() { calls.push("rebuild"); return true; },
    async textContainerUpgrade({ containerName, content }) { await tick(); text[containerName] = content; return true; },
    async audioControl(on) { calls.push(`mic ${on}`); return mic; },
    async shutDownPageContainer(mode) { calls.push(`exit ${mode}`); return true; },
  };
  const app = createEvenApp({
    bridge, config: { serverUrl: "http://s", sttProvider: "soniox" }, now: () => clock.t,
    platform: {
      WebSocket: FakeSocket,
      fetch: async (url) => { posts.push(url.split("/").pop()); return { ok: true, status: 200, json: async () => ({ api_key: "k" }) }; },
      openEvents(_url, o) { opened += 1; push = (v) => o.onData(JSON.stringify({ status: "idle", error: "", topic: "", checking: [], cards: [], ...v })); setTimeout(push); return { close() {} }; },
    },
  });
  await app.open();
  await app.connect("t");
  await tick(20);
  return { app, clock, calls, posts, text, emit: (e) => emit(e), push: (v) => push(v), opened: () => opened, audio: () => emit({ audioEvent: { audioPcm: new Uint8Array(3200) } }) };
}

test("Even: つなぐと聞き取りを始め、カードと状態を別々のコンテナに出す", async () => {
  const s = await setup();
  assert.deepEqual(s.calls.slice(0, 2), ["create", "mic true"]);
  s.audio();
  assert.ok(FakeSocket.all[0].sent.some((x) => x instanceof Uint8Array));
  assert.equal(s.text.status, "聞き取り中");
  s.push({ cards: [{ title: "見出し", summary: "本文。", confidence: "high" }] });
  s.push({ status: "processing", checking: ["語"], cards: [{ title: "見出し", summary: "新しい本文。", confidence: "high" }] });
  await tick(20);
  assert.deepEqual([s.text.body, s.text.status], ["・見出し：新しい本文。", "調べ中: 語"]);
  s.push({}); // カードが消えたら、空白で上書きする
  await tick(20);
  assert.deepEqual([s.text.body, s.text.status], [" ", "聞き取り中"]);
  await s.app.close();
});

test("Even: 聞き取り中のタップでは止めない。メニューで止まり、タップ1つで再開する", async () => {
  const s = await setup();
  s.emit(CLICK);
  await tick(20);
  assert.equal(s.text.status, "聞き取り中");
  s.emit(menu(2));
  await tick(20);
  assert.equal(s.text.status, "停止中。タップで再開");
  assert.equal(s.calls.at(-1), "mic false");
  s.emit(CLICK);
  await tick(20);
  assert.deepEqual([s.text.status, s.calls.at(-1), FakeSocket.all.length], ["聞き取り中", "mic true", 2]);
  s.emit(menu(1));
  await tick();
  assert.equal(s.posts.at(-1), "reset");
  s.emit({ sysEvent: { eventType: 3 } });
  assert.equal(s.calls.at(-1), "exit 1");
  s.emit({ sysEvent: { eventType: 4 } }); // メニューの開閉でも届くので、何もしない
  s.emit({ sysEvent: { eventType: 7 } });
  await tick(20);
  assert.equal(s.calls.at(-1), "mic false");
});

test("Even: 音声が途切れたらマイクを開き直し、戻ったら通信をつなぎ直す", async () => {
  const s = await setup();
  s.audio();
  s.clock.t = 4000;
  s.app.checkMic();
  assert.equal(s.calls.at(-1), "mic true");
  const mics = s.calls.length;
  s.clock.t = 6000;
  s.app.checkMic();
  await tick(20);
  assert.equal(s.calls.length, mics + 1);
  assert.equal(s.text.status, "マイクの音が届きません");
  s.audio();
  await tick(20);
  assert.deepEqual([s.text.status, FakeSocket.all.length], ["聞き取り中", 2]);
  s.audio();
  await tick(20);
  assert.equal(FakeSocket.all.length, 2); // つなぎ直すのは1回だけ
  await s.app.close();
});

test("Even: マイクを開けないことを画面に出す", async () => {
  const s = await setup({ mic: false });
  assert.equal(s.text.status, "マイクを開けません");
  await s.app.close();
});

test("Even: 登録情報の通信先は、設定から作る", () => {
  const config = { serverUrl: "https://sidekick.example.com/x", sttProvider: "soniox", evenPackageId: "com.example.sidekick" };
  const m = manifest(config, { version: "0.1.0", sdkVersion: "0.0.16" });
  const host = new URL(PROVIDERS.soniox.url).host;
  assert.deepEqual(m.permissions[0].whitelist, ["https://sidekick.example.com", `https://${host}`, `wss://${host}`]);
  assert.throws(() => manifest({ ...config, evenPackageId: "com.my-name.app" }, {}), /evenPackageId/);
});

test("Even: XMLHttpRequest で SSE を受け取り、途中で分かれた1件もつなぐ。エラーの本文は渡さない", () => {
  const make = (status) => {
    const x = { status, responseText: "", headers: {}, open() {}, setRequestHeader(k, v) { x.headers[k] = v; }, send() {}, abort() { x.aborted = true; } };
    const got = [], closed = [];
    const conn = openXhrEvents("u", { headers: { Authorization: "Bearer t" }, onData: (d) => got.push(d), onClose: (s) => closed.push(s) }, function () { return x; });
    return { x, got, closed, conn, add(t) { x.responseText += t; x.onprogress(); } };
  };
  const a = make(200);
  a.add('data: {"a"');
  a.add(":1}\n\n: ping\n\n");
  assert.deepEqual(a.got, ['{"a":1}']);
  assert.equal(a.x.headers.Authorization, "Bearer t");
  a.conn.close();
  a.x.onerror();
  assert.deepEqual([a.closed, a.x.aborted], [[], true]); // 自分で閉じたときは、知らせない
  const b = make(401);
  b.add("data: x\n\n");
  b.x.onload();
  assert.deepEqual([b.got, b.closed], [[], [401]]);
});
