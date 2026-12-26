// 招待を作り、スマホで登録し、グラスが「聞き取り中」に変わるまでを動画にする。使っているところの動画は film.mjs で撮る。
//   1. 別の端末で worker/local.py を動かしておく   2. node signup.mjs [--server URL] [--out 出力先(拡張子なし)]
// 画面はどれも本物: 管理画面、登録ページ、Even G2 のアプリ(../even/app.js)を、動いているサーバーにつないで操作する。
import { resolve } from "node:path";
import { parseArgs } from "node:util";
import { SCREENS, textPx, wrap } from "../common/layout.js";
import { createEvenApp } from "../even/app.js";
import { createVideo, FPS, launch, openStage } from "./video.mjs";

const NAME = "友人A";
const VIEW = { width: 388, height: 395 }; // 撮る画面の大きさ。1.2倍にして、デモの画面(466px)に置く
const SCALE = 466 / VIEW.width, URL_BAR = 32;
const TYPE_SEC = 0.12; // 1文字を入れる間隔
const REAL = "登録は、手元のサーバーで実際に動かした画面。操作は自動で、ページを開く待ちは省いた";

const { values } = parseArgs({ options: { server: { type: "string", default: "http://localhost:8788" }, out: { type: "string" } } });
const server = values.server.replace(/\/+$/, "");
if (!(await fetch(`${server}/admin`).catch(() => null))?.ok) {
  console.error(`${server} につながらない。リポジトリの一番上で uv run python worker/local.py を動かしておく`);
  process.exit(1);
}

// ---------------------------------------------------------------- Even G2 のアプリ(グラスと、登録したあとの通信は偽物。Soniox と Claude は使わないので、費用はかからない)

/** つながったままで、何も返さない音声認識。 */
class SilentSocket extends EventTarget {
  constructor() { super(); setTimeout(() => this.dispatchEvent(new Event("open"))); }
  send(x) { if (x === "") this.dispatchEvent(Object.assign(new Event("message"), { data: '{"tokens":[],"finished":true}' })); }
  close() {}
}

function startGlasses() {
  const text = { body: "", status: "" };
  let failed = null;
  const connected = Promise.withResolvers(), code = Promise.withResolvers();
  const app = createEvenApp({
    bridge: {
      onEvenHubEvent() {},
      async createStartUpPageContainer(p) { for (const c of p.textObject) text[c.containerName] = c.content; return 0; },
      async rebuildPageContainer() { return true; },
      async textContainerUpgrade({ containerName, content }) { text[containerName] = content; return true; },
      async audioControl() { return true; },
      async shutDownPageContainer() { return true; },
    },
    config: { serverUrl: server, sttProvider: "soniox", languages: ["ja"] },
    now: () => 0, // 撮影は実時間ではないので、マイクの途切れを見ない
    onMode(m) { if (m === "connected") connected.resolve(performance.now()); },
    onState(s) { failed = s; const m = s.match(/[A-Z0-9]{4}-[A-Z0-9]{4}/); if (m) code.resolve(m[0]); },
    platform: {
      WebSocket: SilentSocket,
      fetch: (url, init) => (url.endsWith("/pair") ? fetch(url, init) : Promise.resolve({ ok: true, status: 200, json: async () => ({ api_key: "demo" }) })),
      openEvents: () => ({ close() {} }),
    },
  });
  const within = (promise, what) => Promise.race([promise, new Promise((_, fail) => setTimeout(() => fail(new Error(`${what}(グラスの表示: ${failed})`)), 15000).unref())]);
  return {
    async open() { await app.open(); app.register(); return within(code.promise, "コードが出ない"); },
    connected: () => within(connected.promise, "登録が済まない"),
    /** いまの画面を行にする。長い行の折り返しは、実機ではグラスがする。 */
    lines() {
      const fold = (l) => (textPx(l, SCREENS.even) > SCREENS.even.width ? wrap(l, SCREENS.even) : [l]);
      return [...text.body.split("\n").flatMap(fold).map((t) => ({ role: "body", text: t.trimEnd() })), { role: "status", text: text.status.trim() }];
    },
    close: () => app.close(),
  };
}

// ---------------------------------------------------------------- 撮影

const browser = await launch();
const glasses = startGlasses();
let user = null;
try {
  const stage = await openStage(browser, "/demo/signup.html");
  await stage.waitForFunction(() => window.draw);
  const video = await createVideo(resolve(values.out ?? `${import.meta.dirname}/out/signup`));
  const context = await browser.newContext({ viewport: VIEW, deviceScaleFactor: 2, colorScheme: "light", locale: "ja-JP" });
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: server });
  const page = await context.newPage();
  // ほかの利用者の呼び名を、動画に写さない
  await page.route("**/admin/api/overview", async (route) => {
    const response = await route.fetch(), o = await response.json();
    user = o.users.findLast((u) => u.name === NAME)?.id ?? user;
    await route.fulfill({ response, json: { ...o, users: o.users.filter((u) => u.id === user) } });
  });

  const state = { chapter: 0, who: "", url: "", screen: "", touch: null, caption: "", lens: [], source: REAL, sec: 0 };
  let frames = 0, drawn = "", shot = null;

  /** いまの状態のまま、sec 秒ぶん撮る。 */
  async function hold(sec) {
    for (let n = Math.round(sec * FPS); n > 0; n--) {
      state.sec = Math.floor(frames / FPS);
      const next = JSON.stringify(state);
      if (next !== drawn) {
        await stage.evaluate((s) => window.draw(s), state);
        shot = await stage.screenshot();
        drawn = next;
      }
      await video.add(shot);
      frames += 1;
    }
  }
  async function look(sec) { // 実際の画面を写し取ってから、撮る
    state.screen = `data:image/png;base64,${(await page.screenshot()).toString("base64")}`;
    await hold(sec);
  }
  async function press(target) {
    await target.scrollIntoViewIfNeeded();
    const b = await target.boundingBox();
    state.touch = { x: (b.x + b.width / 2) * SCALE, y: (b.y + b.height / 2) * SCALE + URL_BAR };
    await look(0.6);
    state.touch = null;
    await target.click();
  }
  async function type(target, text) {
    await press(target);
    for (const c of text) {
      await page.keyboard.insertText(c);
      await look(TYPE_SEC);
    }
  }
  async function scrollTo(top) {
    const from = await page.evaluate(() => scrollY), steps = 24;
    for (let i = 1; i <= steps; i++) {
      await page.evaluate((y) => scrollTo(0, y), from + ((top - from) * (1 - Math.cos((Math.PI * i) / steps))) / 2);
      await look(1 / FPS);
    }
  }

  // 1. サービス提供者が、招待を作る
  Object.assign(state, { who: "サービス提供者のブラウザ", url: `${server}/admin`, caption: "サービス提供者が、管理画面で招待を作る。使う人ごとに、月の上限を決める。" });
  await page.goto(`${server}/admin`);
  await page.waitForFunction(() => document.getElementById("total").textContent);
  await look(2);
  await type(page.locator("#name"), NAME);
  await look(0.6);
  await press(page.getByRole("button", { name: "招待を作る" }));
  await page.locator("#link").waitFor();
  await page.locator("#users section").first().waitFor();
  state.caption = "招待リンクができる。コピーして、使う人に送る。リンクで登録できるのは1台だけ。";
  await page.locator("#link").scrollIntoViewIfNeeded();
  await look(2.5);
  const link = await page.locator("#url").inputValue();
  await press(page.locator("#copy"));
  await look(1);

  // 2. 使う人が、グラスのアプリを開く。コードは、招待リンクとは関係なく出る
  Object.assign(state, { chapter: 1, who: "使う人のスマホ(まだ何も開いていない)", url: "", screen: "", lens: [], caption: "使う人が、グラスで Sidekick のアプリを開く。" });
  await hold(1.5);
  const code = await glasses.open();
  Object.assign(state, { lens: glasses.lines(), caption: "グラスに登録コードが出る。まだ、だれのグラスかは決まっていない。" });
  await hold(3);

  // 3. 使う人が、スマホで招待リンクを開き、コードを入れる
  Object.assign(state, { chapter: 2, who: "使う人のスマホのブラウザ", url: link, caption: "次に、スマホのブラウザで、届いた招待リンクを開く。" });
  await page.goto(link);
  await look(2.5);
  state.caption = "音声と文字がどこに送られるかを読み、確かめる。";
  await scrollTo(await page.locator("table").evaluate((e) => e.offsetTop - 12));
  await look(2.5);
  await scrollTo(await page.evaluate(() => document.documentElement.scrollHeight - innerHeight));
  await press(page.locator("#agree"));
  await look(0.6);
  state.caption = "グラスに出ているコードを入れる。これで、招待とグラスが結び付く。";
  await type(page.locator("#code"), code);
  await look(0.6);
  await press(page.locator("#send"));
  await page.getByText("登録できた").waitFor();
  const accepted = performance.now();
  state.caption = "登録できた。グラスのアプリが気づくのを待つ。";
  await page.evaluate(() => scrollTo(0, 0));
  const waited = ((await glasses.connected()) - accepted) / 1000; // 実際にかかった時間だけ、待つところを見せる
  await look(Math.max(waited, 1));
  await new Promise((ok) => setTimeout(ok, 200)); // 聞き取りが始まるまで
  Object.assign(state, { lens: glasses.lines(), caption: "グラスが「聞き取り中」に変わる。これで使い始められる。" });
  await look(3);
  await video.finish();
  console.log(`登録から、グラスが変わるまで: ${waited.toFixed(1)}秒(実測)`);
} finally {
  await glasses.close();
  await browser.close();
  if (user) { // 撮影で作った利用者を消す
    await fetch(`${server}/admin/api/remove_user`, { method: "POST", headers: { "Content-Type": "application/json", Origin: server }, body: JSON.stringify({ user }) })
      .then((r) => { if (!r.ok) throw new Error(String(r.status)); }).catch((e) => console.error(`利用者「${NAME}」を消せなかった (${e.message})。管理画面で消す`));
  }
}
