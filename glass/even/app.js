// Even G2 の接続部分: マイク、描画、操作を、共通部品(../common/sidekick.js)につなぐ。
// bridge は Even Hub SDK。ここでは SDK を取り込まず、番号は SDK の列挙の値を書く。
import { errorText } from "../common/display.js";
import { SCREENS } from "../common/layout.js";
import { pair } from "../common/pair.js";
import { createSidekick } from "../common/sidekick.js";
import { openXhrEvents } from "./events.js";

const EVENT = { CLICK: 0, DOUBLE_CLICK: 3, ABNORMAL_EXIT: 6, SYSTEM_EXIT: 7 };
const MENU = { NEW: 1, TOGGLE: 2 };
const STATE_TEXT = { connecting: "接続中", listening: "聞き取り中", stopped: "停止中。タップで再開" };
const PAIR_WAIT = "登録を待っています";
const pairText = (code) => `登録コード　${code}\n\n招待リンクを開いて、このコードを入れてください`;
const ENTER_TOKEN = "スマホの画面で、グラス用トークンを入れてください";
const WRONG_TOKEN = "トークンが違います。スマホの画面で、入れ直してください";

const MIC_CHECK_MS = 2000;
const MIC_SILENT_MS = 5000; // 音声は100 ms ごとに届く。これだけ届かなければ、止まったとみなす

const screen = SCREENS.even;
const LEFT = (576 - screen.width) / 2, TOP = (288 - screen.rows * screen.linePx) / 2;
const BODY = { containerID: 1, containerName: "body" };
const STATUS = { containerID: 2, containerName: "status" };
const STATUS_COLOR = 1; // 0〜4 の明るさ。カード(既定の4)より暗くする

/** 起動時の画面。カードと状態の行の2つに分け、状態の行だけを暗くする。 */
function page(status) {
  const box = { xPosition: LEFT, width: screen.width };
  const bodyPx = (screen.rows - 1) * screen.linePx;
  return {
    containerTotalNum: 2,
    textObject: [
      { ...BODY, ...box, yPosition: TOP, height: bodyPx, content: " ", isEventCapture: 1 },
      { ...STATUS, ...box, yPosition: TOP + bodyPx, height: screen.linePx, content: status || " ", textColor: STATUS_COLOR, isEventCapture: 0 },
    ],
    menuObject: { menuItems: [{ itemID: MENU.NEW, itemName: "新しい会話" }, { itemID: MENU.TOGGLE, itemName: "聞き取りの停止・再開" }] },
  };
}

/**
 * onState(text) は、スマホの画面に出す状態。onMode は、"pairing"(コードで登録中)、"token"(トークンの入力待ち)、"connected" で呼ぶ。
 * saveToken(token) は、登録で得たトークンを保存する。platform は createSidekick と pair に渡す(テスト用)。
 * onCards(cards) は出ているカードを、onNewConversation() は会話が新しくなったことを知らせる。
 * open() で画面を作る。トークンがあれば connect(token)、なければ register() を呼ぶ。使えないトークンなら、自分で登録に移る。
 */
export function createEvenApp({ bridge, config, onState, onMode, onCards, onNewConversation, saveToken, platform = { openEvents: openXhrEvents }, now = Date.now }) {
  let sidekick = null, listening = "stopped", lastAudio = 0, interrupted = false, opening = false, timer = null;
  let session = 0, pairing = null, retryPairing = false; // session は、つなぎ直しや登録のたびに増やし、古い方の結果を捨てる

  // 描画は1つずつ送る。送っている間に変わったら、最後の内容だけを送る
  const shown = new Map(), wanted = new Map();
  let drawing = false;
  async function draw(container, content) {
    wanted.set(container, content || " "); // 空の文字列では、前の文字が消えないおそれがある
    if (drawing) return;
    drawing = true;
    for (;;) {
      const next = [...wanted].find(([c, text]) => shown.get(c) !== text);
      if (!next) break;
      const [c, text] = next;
      shown.set(c, text);
      const ok = await bridge.textContainerUpgrade({ ...c, content: text }).catch(() => false);
      if (!ok) { shown.delete(c); break; } // 次に描くときに、送り直す
    }
    drawing = false;
  }

  function show(body, status, state = status) {
    draw(BODY, body);
    draw(STATUS, status);
    onState?.(state);
  }

  function onFrame({ lines }) {
    show(lines.filter((l) => l.role === "body").map((l) => l.text).join("\n"), lines.find((l) => l.role === "status").text);
  }

  async function openMic() {
    if (opening) return;
    opening = true;
    lastAudio = now(); // 開いてから届くまでの猶予
    const ok = await bridge.audioControl(true).catch(() => false);
    opening = false;
    if (!ok) sidekick?.setDeviceError("マイクを開けません");
  }

  function start() {
    if (listening !== "stopped") return;
    interrupted = false;
    sidekick.setDeviceError("");
    sidekick.start();
    openMic();
    clearInterval(timer);
    timer = setInterval(checkMic, MIC_CHECK_MS);
  }

  // ロックや割り込みで音声が途切れたら、マイクを開き直す。音声が戻ったら、切れているかもしれない通信もつなぎ直す
  function checkMic() {
    if (listening === "stopped" || opening || now() - lastAudio < MIC_SILENT_MS) return;
    if (!interrupted) sidekick.setDeviceError("マイクの音が届きません");
    interrupted = true;
    openMic();
  }

  function onAudio(pcm) {
    if (listening === "stopped") return;
    // 止まっていた間はタイマーも動かないので、届いた間隔でも確かめる
    if (interrupted || now() - lastAudio >= MIC_SILENT_MS) {
      interrupted = false;
      sidekick.resume();
    }
    lastAudio = now();
    sidekick.setDeviceError("");
    sidekick.sendAudio(pcm);
  }

  const toggle = () => { if (sidekick) listening === "stopped" ? start() : sidekick.stop(); };
  const newConversation = () => sidekick?.newConversation().then(() => onNewConversation?.()).catch(() => sidekick?.setDeviceError("新しい会話にできません"));

  async function close() {
    session += 1;
    pairing?.abort();
    pairing = null;
    retryPairing = false;
    clearInterval(timer);
    const old = sidekick;
    sidekick = null;
    await old?.close();
  }

  async function connect(token) {
    const closed = close(), mine = session;
    await closed;
    if (mine !== session) return;
    listening = "stopped";
    sidekick = createSidekick({
      config, token, screen, platform,
      stateText: STATE_TEXT,
      onFrame: (f) => mine === session && onFrame(f),
      onCards: (cards) => mine === session && onCards?.(cards),
      onUnauthorized: () => mine === session && register({ refused: true }),
      onListening(state) {
        listening = state;
        if (state !== "stopped") return;
        clearInterval(timer);
        bridge.audioControl(false).catch(() => {});
      },
    });
    onMode?.("connected");
    start();
  }

  /** コードをグラスに出し、登録されるのを待って、つなぐ。refused は、持っていたトークンが使えなかったとき。 */
  async function register({ refused = false } = {}) {
    const closed = close(), mine = session;
    await closed;
    if (mine !== session) return;
    const { signal } = pairing = new AbortController();
    onMode?.("pairing");
    show(" ", "登録の準備中");
    try {
      const token = await pair({
        serverUrl: config.serverUrl, signal, fetch: platform.fetch, wait: platform.wait,
        onCode(code) {
          if (mine === session) show(pairText(code), refused ? errorText("unauthorized") : PAIR_WAIT, `登録コード: ${code}`);
        },
      });
      if (mine !== session) return;
      await saveToken?.(token).catch(() => {}); // 保存できなくても、今回は使える
      if (mine === session) await connect(token);
    } catch (e) {
      if (mine !== session) return;
      if (e.status === 404) { // コードでの登録がないサーバー(ローカル版)
        onMode?.("token");
        const text = refused ? WRONG_TOKEN : ENTER_TOKEN;
        return show(text, " ", text);
      }
      retryPairing = true;
      const reason = errorText(e.code);
      show(`${reason}\n\nタップでやり直す`, " ", reason);
    }
  }

  function onEvent(e) {
    if (e.audioEvent) return sidekick && onAudio(e.audioEvent.audioPcm);
    if (e.menuItemClickEvent) {
      if (e.menuItemClickEvent.itemID === MENU.NEW) newConversation();
      if (e.menuItemClickEvent.itemID === MENU.TOGGLE) toggle();
      return;
    }
    if (!e.sysEvent) return;
    const type = e.sysEvent.eventType ?? EVENT.CLICK; // 0(タップ)は、省かれて届く
    // 聞き取り中のタップでは止めない。メニューを開く操作(タップのあとに長押し)や誤操作で、気づかずに止まるのを避ける
    if (type === EVENT.CLICK && sidekick && listening === "stopped") start();
    if (type === EVENT.CLICK && retryPairing) register();
    if (type === EVENT.DOUBLE_CLICK) bridge.shutDownPageContainer(1); // 終了の確認を出す(公式の決まり)
    if (type === EVENT.SYSTEM_EXIT || type === EVENT.ABNORMAL_EXIT) close();
  }

  return {
    async open() {
      bridge.onEvenHubEvent(onEvent);
      const first = page("準備中");
      // 作れるのは起動時の1回だけ。開発中の再読み込みでは失敗するので、作り直す
      if ((await bridge.createStartUpPageContainer(first)) !== 0) await bridge.rebuildPageContainer(first);
    },
    connect, register, toggle, newConversation, checkMic, close,
  };
}
