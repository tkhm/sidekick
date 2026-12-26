// Even G2 の接続部分のテスト(費用なし。SDK と通信は偽物)。シミュレーターでの確認は even/check-simulator.mjs。
import assert from "node:assert/strict";
import { test } from "node:test";
import { PROVIDERS } from "../common/stt.js";
import { createEvenApp } from "../even/app.js";
import { manifest } from "../even/build.mjs";
import { openXhrEvents } from "../even/events.js";
import { createHistory } from "../even/history.js";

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

async function setup({ mic = true, token = "t", respond = () => null } = {}) {
  FakeSocket.all = [];
  const clock = { t: 0 }, calls = [], posts = [], text = {}, modes = [], saved = [];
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
    onMode: (m) => modes.push(m), saveToken: async (t) => { saved.push(t); },
    platform: {
      WebSocket: FakeSocket,
      wait: () => tick(2),
      fetch: async (url, { method, headers }) => {
        const path = url.split("/").pop();
        posts.push(path);
        const [status, body] = respond(`${method} ${path}`, headers) ?? [200, { api_key: "k" }];
        return { ok: status < 300, status, json: async () => body };
      },
      openEvents(_url, o) { opened += 1; push = (v) => o.onData(JSON.stringify({ status: "idle", error: "", topic: "", checking: [], cards: [], ...v })); setTimeout(push); return { close() {} }; },
    },
  });
  await app.open();
  token ? await app.connect(token) : app.register();
  await tick(20);
  return { app, clock, calls, posts, text, modes, saved, emit: (e) => emit(e), push: (v) => push(v), opened: () => opened, audio: () => emit({ audioEvent: { audioPcm: new Uint8Array(3200) } }) };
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

test("Even: トークンがなければコードを出し、登録されたら保存して聞き取りを始める", async () => {
  let state = "waiting";
  const s = await setup({ token: null, respond: (r) => ({ "POST pair": [200, { token: "new", code: "BCDF-2345" }], "GET pair": [200, { state }] })[r] });
  assert.match(s.text.body, /BCDF-2345/);
  s.emit(CLICK); // 待っている間のタップでは、コードを替えない
  assert.deepEqual([s.modes, s.saved, s.calls.includes("mic true")], [["pairing"], [], false]);
  state = "ready";
  await tick(40);
  assert.deepEqual([s.modes.at(-1), s.saved, s.calls.at(-1), s.text.status, s.text.body], ["connected", ["new"], "mic true", "聞き取り中", " "]);
  await s.app.close();
});

test("Even: 使えないトークンなら登録に戻る。コードでの登録がないサーバーでは、トークンの入力を求める", async () => {
  const refuse = (r) => r === "POST stt-key" && [401, { error: "unauthorized" }];
  const a = await setup({ respond: (r) => refuse(r) || { "POST pair": [200, { token: "new", code: "BCDF-2345" }], "GET pair": [200, { state: "waiting" }] }[r] });
  await tick(20);
  assert.match(a.text.body, /BCDF-2345/);
  assert.deepEqual([a.text.status, a.modes.at(-1), a.calls.at(-1)], ["登録されていない端末です", "pairing", "mic false"]);
  await a.app.connect("typed"); // 待っている間に、トークンを直接入れても、登録の方は止まる
  await a.app.close();
  const polls = a.posts.length;
  await tick(20);
  assert.equal(a.posts.length, polls);
  const b = await setup({ respond: (r) => refuse(r) || (r === "POST pair" && [404, { error: "not found" }]) });
  await tick(20);
  assert.match(b.text.body, /トークンが違います/);
  assert.equal(b.modes.at(-1), "token");
  await b.app.close();
});

test("Even: 登録を始められなければ理由を出し、タップでやり直す", async () => {
  let busy = true;
  const s = await setup({ token: null, respond: (r) => ({ "POST pair": busy ? [503, { error: "pair_busy" }] : [200, { token: "new", code: "BCDF-2345" }], "GET pair": [200, { state: "waiting" }] })[r] });
  assert.match(s.text.body, /混み合って[^]*タップ/);
  busy = false;
  s.emit(CLICK);
  await tick(20);
  assert.match(s.text.body, /BCDF-2345/);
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

test("Even: カードの記録は、同じカードを重ねず、会話ごとに新しい順で残し、7日で消す", async () => {
  const card = (id) => ({ id, title: id, summary: "本文", url: `https://example.com/${id}`, confidence: "high" });
  const clock = { t: 0 }, store = { text: "" };
  let talks;
  const open = async () => {
    const h = createHistory({ load: async () => store.text, save: async (t) => { store.text = t; return true; }, onChange: (x) => { talks = x; }, now: () => clock.t });
    await h.open();
    return h;
  };
  const ids = () => talks.map((t) => t.cards.map((c) => c.id).join(""));
  let h = await open();
  h.add([card("b"), card("a")]);
  h.add([card("c"), card("b"), card("a")]);
  assert.deepEqual(ids(), ["cba"]);
  assert.equal(talks[0].cards[0].url, "https://example.com/c");
  h.newTalk();
  h.add([card("c")]); // 区切る前のカードが遅れて届いても、新しい会話に入れない
  h.add([card("d")]);
  clock.t = 31 * 60000; // 途切れたら、別の会話にする
  h.add([card("e")]);
  assert.deepEqual(ids(), ["e", "d", "cba"]);
  await tick();
  clock.t = 7 * 24 * 3600000 + 1;
  h = await open();
  assert.deepEqual(ids(), ["e"]);
  h.add([card("f"), card("e")]);
  await h.clear();
  h = await open(); // 開き直しても、グラスに出たままのカードは戻らない
  h.add([card("f"), card("e")]);
  assert.deepEqual(ids(), []);
  assert.ok(!store.text.includes("example.com"));
  h.add([card("g"), card("f")]);
  assert.deepEqual(ids(), ["g"]);
});

test("Even: 記録が壊れていれば空から始め、保存できなければ知らせる", async () => {
  let failed = 0, talks;
  const h = createHistory({ load: async () => "{", save: async () => false, onChange: (x) => { talks = x; }, onSaveError: () => { failed += 1; } });
  await h.open();
  h.add(Array.from({ length: 250 }, (_, i) => ({ id: `c${i}`, title: "", summary: "", url: "" })));
  await tick();
  assert.deepEqual([failed, talks[0].cards.length], [1, 200]);
});
