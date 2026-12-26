// 共通部品のテスト(費用なし。通信は偽物)。実行: cd glass && npm test
import assert from "node:assert/strict";
import { test } from "node:test";
import { createApi } from "../common/api.js";
import { buildDisplay } from "../common/display.js";
import { sseParser } from "../common/events.js";
import { layoutCards, rokidScreen, SCREENS, statusLine, textPx, wrap } from "../common/layout.js";
import { createSidekick } from "../common/sidekick.js";
import { pair } from "../common/pair.js";
import { soniox } from "../common/soniox.js";
import { createStt } from "../common/stt.js";
import { UtteranceBuilder } from "../common/utterance.js";

const tick = (ms = 0) => new Promise((ok) => setTimeout(ok, ms));
const reply = (body, status = 200) => ({ ok: status < 300, status, json: async () => body });

function builder() {
  const out = [];
  const clock = { t: 0 };
  const b = new UtteranceBuilder({ onUtterance: (text, o) => out.push({ text, ...o }), now: () => clock.t, idPrefix: "x" });
  return { b, out, clock };
}

test("暫定は Web 版と同じ条件(20字、以後20字増、3秒以上)で送り、同じ uid で確定する", () => {
  const { b, out, clock } = builder();
  b.update("", "あ".repeat(19));
  assert.equal(out.length, 0);
  b.update("", "あ".repeat(20));
  assert.deepEqual(out.map((o) => [o.text.length, o.provisional]), [[20, true]]);
  clock.t = 2000;
  b.update("", "あ".repeat(45)); // 伸びたが、3秒たっていない
  assert.equal(out.length, 1);
  clock.t = 3000;
  b.update("", "あ".repeat(45));
  assert.equal(out.length, 2);
  clock.t = 4000;
  b.update("あ".repeat(46), "");
  b.end();
  assert.deepEqual(out[2], { text: "あ".repeat(46), uid: "x-1", provisional: false, heardMs: 4000 });
  b.update("次", "");
  b.end();
  assert.equal(out[3].uid, "x-2");
});

test("区切りが来ない長い発話は途中で切り、文字を失わない。何も聞こえない区切りは送らない", () => {
  const { b, out } = builder();
  b.end();
  assert.equal(out.length, 0);
  b.update("い".repeat(300), "うえ");
  assert.deepEqual([out.at(-1).text.length, out.at(-1).provisional], [300, false]);
  b.update("うえ", "");
  b.end();
  assert.equal(out.at(-1).text, "うえ");
});

test("Soniox: 確定・暫定・区切り・終了・エラーを読み分ける", () => {
  const tokens = [{ text: "スタール", is_final: true }, { text: "<end>", is_final: true }, { text: "そう", is_final: false }];
  assert.deepEqual(soniox.parse(JSON.stringify({ tokens })), [
    { type: "text", final: "スタール", interim: "" }, { type: "end" }, { type: "text", final: "", interim: "そう" }]);
  assert.deepEqual(soniox.parse(JSON.stringify({ tokens: [], finished: true })), [{ type: "finished" }]);
  assert.equal(soniox.parse(JSON.stringify({ error_code: 402 }))[0].fatal, true);
  assert.equal(soniox.parse(JSON.stringify({ error_code: 503 }))[0].fatal, false);
  assert.ok(!soniox.start({ languages: ["ja"] }).includes("api_key"));
});

class FakeSocket extends EventTarget {
  static all = [];
  constructor(url, protocols) { super(); Object.assign(this, { url, protocols, sent: [], closed: false }); FakeSocket.all.push(this); }
  send(d) { this.sent.push(d); if (d === "") this.message({ tokens: [], finished: true }); }
  close() { this.closed = true; }
  open() { this.dispatchEvent(new Event("open")); }
  message(m) { this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(m) })); }
}

function sttSetup(getKey) {
  FakeSocket.all = [];
  const got = { utterances: [], states: [], errors: [], keys: 0 };
  const stt = createStt({
    getKey: getKey ?? (async () => ({ api_key: `k${++got.keys}` })), WebSocket: FakeSocket,
    onUtterance: (text, o) => got.utterances.push([text, o.provisional]), onState: (s) => got.states.push(s), onError: (e) => got.errors.push(e),
  });
  return { stt, got };
}

test("STT: つながる前の音声をためて順に送り、止めると残りを待って閉じる", async () => {
  const { stt, got } = sttSetup();
  const shared = new Int16Array([1, 2]);
  stt.start();
  stt.sendAudio(shared);
  shared[0] = 9; // 呼び出し側が領域を使い回しても、ためた分は変わらない
  await tick();
  const s = FakeSocket.all[0];
  assert.deepEqual(s.protocols, ["soniox-api-key", "k1"]);
  s.open();
  stt.sendAudio(shared);
  assert.equal(JSON.parse(s.sent[0]).sample_rate, 16000);
  assert.deepEqual([...new Int16Array(s.sent[1])], [1, 2]);
  assert.deepEqual([...new Int16Array(s.sent[2])], [9, 2]);
  s.message({ tokens: [{ text: "はい", is_final: true }] });
  await stt.stop();
  assert.deepEqual(got.utterances, [["はい", false]]);
  assert.ok(s.closed);
  assert.equal(got.states.at(-1), "stopped");
});

test("STT: 切れたら途中の文字を確定として残し、新しいキーでつなぎ直す", async () => {
  const { stt, got } = sttSetup();
  stt.start();
  await tick();
  const s = FakeSocket.all[0];
  s.open();
  s.message({ tokens: [{ text: "とちゅう", is_final: false }] });
  s.dispatchEvent(new Event("close"));
  assert.deepEqual(got.utterances, [["とちゅう", false]]);
  await tick(600);
  assert.equal(FakeSocket.all[1].protocols[1], "k2");
  await stt.stop();
});

test("STT: 残高切れとキーの回数の上限では、つなぎ直さずに止まる", async () => {
  const a = sttSetup();
  a.stt.start();
  await tick();
  FakeSocket.all[0].open();
  FakeSocket.all[0].message({ error_code: 402 });
  assert.deepEqual(a.got.errors, [{ code: "soniox_402", fatal: true }]);
  assert.equal(a.got.states.at(-1), "stopped");

  const api = createApi({ serverUrl: "http://s", token: "t", fetch: async () => reply({ error: "stt_key_limit" }, 429) });
  const b = sttSetup(api.sttKey);
  b.stt.start();
  await tick(5);
  assert.deepEqual(b.got.errors, [{ code: "stt_key_limit", fatal: true }]);
});

test("API: 発話は順番に送り、送る前の古い暫定は捨てる", async () => {
  const sent = [];
  const api = createApi({ serverUrl: "http://s/", token: "tok", fetch: async (url, init) => {
    assert.equal(url, "http://s/glass/api/utterance");
    assert.equal(init.headers.Authorization, "Bearer tok");
    await tick(5);
    sent.push(JSON.parse(init.body));
    return reply({ ok: true });
  } });
  await Promise.all([
    api.sendUtterance("まえ", { uid: "1" }),
    api.sendUtterance("途中", { uid: "2", provisional: true }),
    api.sendUtterance("途中まで", { uid: "2", provisional: true }),
    api.sendUtterance("あ".repeat(600), { uid: "2", heardMs: 12.6 }),
  ]);
  assert.deepEqual(sent.map((b) => [b.uid, b.provisional, b.text.length, b.heard_ms]), [["1", false, 2, undefined], ["2", false, 500, 13]]);
});

test("API: 状態の購読は、切れたらつなぎ直し、トークンの誤りでは止まる", async () => {
  const opened = [], links = [], views = [], errors = [];
  const api = createApi({ serverUrl: "http://s", token: "t", openEvents: (url, o) => { opened.push(o); return { close() {} }; } });
  const sub = api.subscribe({ onView: (v) => views.push(v), onLink: (ok) => links.push(ok), onError: (e) => errors.push(e.code) });
  opened[0].onData('{"status":"idle"}');
  opened[0].onClose(0);
  opened[0].onClose(0); // 古い接続の通知は無視する
  sub.reconnect();
  await tick(5);
  assert.equal(opened.length, 2);
  opened[1].onClose(401);
  assert.deepEqual([views.length, links[0], links.at(-1), errors], [1, true, false, ["unauthorized"]]);
  await tick(1100);
  assert.equal(opened.length, 2);
});

test("SSE: 途中で切れた塊と ping を読める", () => {
  const got = [];
  const feed = sseParser((d) => got.push(d));
  feed("data: {\"a\"");
  feed(":1}\n\n: ping\n\nda");
  feed("ta: 2\r\n\r\n");
  assert.deepEqual(got, ['{"a":1}', "2"]);
});

const LONG = "個人向けの有料プランはProが月20ドル(税込み約3,500円)で、使用量の多い人向けのMaxは月100ドルから。無料のFreeは回数の制限が厳しめで、混雑時は待たされることがある。";
const CARDS = [
  { id: "a", title: "Claudeの料金の目安", summary: LONG, confidence: "low" },
  { id: "b", title: "個人で試すならFree", summary: LONG, confidence: "high" },
  { id: "c", title: "明細を分析する手順", summary: LONG.repeat(4), confidence: "high" }];
const view = (over) => ({ status: "idle", error: "", topic: "話題", checking: [], cards: CARDS, ...over });

test("表示: 状態の行は、エラー、調べている語、話題の順に出す", () => {
  const busy = { status: "processing", checking: ["語", "別の語"] };
  assert.equal(buildDisplay(view(busy)).status, "調べ中: 語、別の語");
  assert.equal(buildDisplay(view({ ...busy, error: "失敗" })).status, "失敗");
  assert.equal(buildDisplay(view({ cards: [] })).status, "話題: 話題");
  assert.equal(buildDisplay(view()).status, "");
  assert.equal(buildDisplay(null, { linkLost: true }).notice, "接続が切れました");
});

test("割り付け: 行は幅に収まり、文字を失わず、数字と句読点を変な位置で切らない", () => {
  for (const screen of [SCREENS.even, ...[15, 18, 20].map(rokidScreen)]) {
    const lines = wrap(LONG, screen);
    assert.equal(lines.join(""), LONG);
    for (const l of lines) {
      assert.ok(textPx(l, screen) <= screen.width, l);
      assert.doesNotMatch(l, /^[、。)]/);
    }
    assert.ok(lines.some((l) => l.includes("3,500")));
    assert.equal(wrap("x".repeat(100), screen).join(""), "x".repeat(100)); // 1行より長い英数字
    assert.ok(textPx(statusLine(LONG, screen), screen) <= screen.width);
  }
  assert.deepEqual(wrap("ｶﾞｲﾄﾞ", SCREENS.even), ["ガイド"]);
  assert.deepEqual(wrap("", SCREENS.even), []);
});

// 行を、カードごとの文に戻す
const texts = (lines) => lines.filter((l) => l.role === "body").reduce((out, { text }) => {
  if (text[0] === "・") out.push(text.slice(1));
  else { assert.equal(text[0], "　"); out[out.length - 1] += text.slice(1); }
  return out;
}, []);

test("割り付け: 目安の長さ(見出し20字、本文50字)のカードは、どちらの機種でも3件が全文入る", () => {
  const bodies = ["あ".repeat(49) + "。", "毎日使うならPro(月20ドル、約3,500円)。長い資料はFreeだと制限に早く届くことがある。", "「スタール」は2019年開店のスパイスカレーの店。昼は11:30から、売り切れで早じまいする。"];
  const cards = bodies.map((body) => ({ title: "見".repeat(20), body, tentative: true }));
  for (const screen of Object.values(SCREENS)) {
    const lines = layoutCards(cards, screen);
    assert.ok(lines.length <= screen.rows - 1);
    for (const l of lines) assert.ok(textPx(l.text, screen) <= screen.width);
    assert.deepEqual(texts(lines), bodies.map((b) => `${"見".repeat(20)}(仮)：${b}`));
  }
});

test("割り付け: 入らない古いカードは出さず、長すぎる最新のカードは文の区切りで終わる", () => {
  for (const screen of [SCREENS.even, ...[15, 18, 20].map(rokidScreen)]) {
    const card = (title, body) => ({ title, body, tentative: false });
    const two = layoutCards([card("新", "短い。"), card("古", LONG.repeat(8))], screen);
    assert.deepEqual(texts(two), ["新：短い。"]);
    const cut = texts(layoutCards([card("新", LONG.repeat(8))], screen))[0].slice(2);
    assert.ok(cut.endsWith("。") && LONG.repeat(8).startsWith(cut) && cut.length >= LONG.length);
    assert.equal(layoutCards([card("新", "あ".repeat(2000))], screen).length, screen.rows - 1);
    assert.deepEqual(layoutCards([], screen), []);
    const four = layoutCards(["a", "b", "c", "d"].map((t) => card(t, "短い。")), screen);
    assert.deepEqual(four.map((l) => l.role), ["body", "body", "body"]);
  }
});

test("組み合わせ: 新しい順に出し、画面を替えると割り付け直す", () => {
  const frames = [];
  let push;
  const app = createSidekick({ config: { serverUrl: "http://s" }, token: "t", screen: SCREENS.even, onFrame: (f) => frames.push(f),
    platform: { WebSocket: FakeSocket, openEvents: (_url, o) => { push = (v) => o.onData(JSON.stringify(v)); return { close() {} }; } } });
  push(view({ status: "processing", checking: ["語"], cards: CARDS.slice(0, 1) }));
  assert.deepEqual(texts(frames.at(-1).lines), [`Claudeの料金の目安(仮)：${LONG}`]);
  assert.deepEqual(frames.at(-1).lines.at(-1), { role: "status", text: "調べ中: 語" });
  const before = frames.at(-1).lines.length;
  app.setScreen(rokidScreen(20));
  assert.ok(frames.at(-1).lines.length > before);
  push(view({ cards: [CARDS[1], CARDS[0]] }));
  assert.ok(texts(frames.at(-1).lines)[0].startsWith("個人で試すならFree："));
  app.close();
});

test("組み合わせ: トークンが使えないことを、どの経路で分かっても1回だけ知らせる", async () => {
  let refused = 0, close;
  const app = createSidekick({ config: { serverUrl: "http://s" }, token: "t", screen: SCREENS.even, onFrame() {}, onUnauthorized: () => { refused += 1; },
    platform: { WebSocket: FakeSocket, fetch: async () => reply({ error: "unauthorized" }, 401), openEvents: (_url, o) => { close = o.onClose; return { close() {} }; } } });
  app.start(); // 一時キーを断られる
  await tick(5);
  assert.equal(refused, 1);
  close(401);
  await app.sendText("発話").catch(() => {});
  assert.equal(refused, 1);
  await app.close();
});

test("状態の行: 聞き取りの状態は、止まっているときは話題より優先し、異常よりは後にする", async () => {
  const frames = [];
  let push;
  const status = () => frames.at(-1).lines.at(-1).text;
  const app = createSidekick({ config: { serverUrl: "http://s" }, token: "t", screen: SCREENS.even, onFrame: (f) => frames.push(f),
    stateText: { connecting: "接続中", listening: "聞き取り中", stopped: "停止中" },
    platform: { WebSocket: FakeSocket, fetch: async () => reply({ api_key: "k" }), openEvents: (_url, o) => { push = (v) => o.onData(JSON.stringify(v)); return { close() {} }; } } });
  push(view({ cards: [] }));
  assert.equal(status(), "停止中");
  app.start();
  assert.equal(status(), "接続中");
  await tick(5);
  FakeSocket.all.at(-1).open();
  assert.equal(status(), "話題: 話題");
  push(view({ cards: [], topic: "" }));
  assert.equal(status(), "聞き取り中");
  app.setDeviceError("マイクを開けません");
  assert.equal(status(), "マイクを開けません");
  app.setDeviceError("");
  assert.equal(status(), "聞き取り中");
  await app.close();
});

test("STT: キーの時間が切れたら、エラーを出さずに次のキーで続け、その間の音声を失わない", async () => {
  const { stt, got } = sttSetup();
  stt.start();
  await tick();
  const first = FakeSocket.all[0];
  first.open();
  first.message({ tokens: [{ text: "途中", is_final: true }] });
  first.message({ tokens: [], error_code: 403, error_message: "Temporary API key session duration limit exceeded." });
  stt.sendAudio(new Int16Array([5]));
  await tick();
  const second = FakeSocket.all[1];
  second.open();
  assert.deepEqual([...new Int16Array(second.sent[1])], [5]);
  assert.deepEqual([got.errors.filter(Boolean), got.keys, first.closed], [[], 2, true]);
  assert.deepEqual(got.utterances.at(-1), ["途中", false]); // 切れる前に聞こえた分は、確定して送る
  assert.equal(soniox.parse(JSON.stringify({ error_code: 403, error_message: "Forbidden" }))[0].type, "error");
  await stt.stop();
});

test("登録: コードを出して待ち、切れたら新しいコードにし、圏外でも待ち続ける", async () => {
  const codes = [];
  const sent = [];
  const replies = [reply({ token: "t1", code: "AAAA-2222" }), reply({ state: "waiting" }), null, reply({ state: "expired" }), reply({ token: "t2", code: "BBBB-3333" }), reply({ state: "ready" })];
  const fetch = async (url, o) => {
    sent.push([o.method, url, o.headers.Authorization]);
    const r = replies.shift();
    if (!r) throw new Error("offline");
    return r;
  };
  assert.equal(await pair({ serverUrl: "http://s/", onCode: (c) => codes.push(c), fetch, wait: async () => {} }), "t2");
  assert.deepEqual(codes, ["AAAA-2222", "BBBB-3333"]);
  assert.deepEqual([sent[0], sent[1]], [["POST", "http://s/glass/api/pair", undefined], ["GET", "http://s/glass/api/pair", "Bearer t1"]]);
  await assert.rejects(pair({ serverUrl: "http://s", onCode() {}, fetch: async () => reply({ error: "pair_busy" }, 503) }), { code: "pair_busy" });
});

test("表示: 上限が近いことを、調べていないときに出す", () => {
  assert.equal(buildDisplay(view({ near_limit: true })).status, "今月の残りが少なくなりました");
  assert.equal(buildDisplay(view({ near_limit: true, status: "processing", checking: ["語"] })).status, "調べ中: 語");
});
