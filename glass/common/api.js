// グラス用の入口(/glass/api/)との通信。発話の送信、会話の区切り、一時キーの取得、状態の購読。
// 機種による違い(SSE の開き方など)は、引数で差し替える。
import { openFetchEvents } from "./events.js";

const MAX_TEXT = 500; // 1回に送る文字の上限(Web 版の common.js と同じ。超えたら、後ろ側だけを送る)
const RETRY_MS = [1000, 3000, 8000]; // 確定した発話を送り直す間隔
const RECONNECT_MIN_MS = 1000;
const RECONNECT_MAX_MS = 30000;
const SILENCE_MS = 40000; // サーバーは15秒ごとに ping を送る。これだけ何も届かなければ、切れたとみなす

export class ApiError extends Error {
  constructor(status, code) {
    super(code || `HTTP ${status}`);
    this.status = status; // 0 は、届かなかった
    this.code = code || `http_${status}`;
  }
  get retryable() { return this.status === 0 || this.status >= 500; }
}

const wait = (ms) => new Promise((ok) => setTimeout(ok, ms));

export function createApi({ serverUrl, token, sttProvider = "soniox", fetch = globalThis.fetch.bind(globalThis), openEvents = openFetchEvents }) {
  const base = `${serverUrl.replace(/\/+$/, "")}/glass/api`;
  const auth = { Authorization: `Bearer ${token}` };

  async function post(path, body = {}) {
    let r;
    try {
      r = await fetch(`${base}/${path}`, { method: "POST", headers: { ...auth, "Content-Type": "application/json" }, body: JSON.stringify(body) });
    } catch {
      throw new ApiError(0, "network");
    }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new ApiError(r.status, data.error);
    return data;
  }

  // 発話は1件ずつ、順番に送る。同時に送ると、古い暫定の文字が、あとから確定した文字を上書きしうる。
  const queue = [];
  let sending = false;
  async function drain() {
    if (sending) return;
    sending = true;
    while (queue.length) {
      const job = queue.shift();
      for (let i = 0; ; i++) {
        try {
          await post("utterance", job.body);
          job.done();
          break;
        } catch (e) {
          // 暫定の文字は、次の暫定か確定で置き換わるので、送り直さない
          if (job.body.provisional || !e.retryable || i >= RETRY_MS.length) { job.fail(e); break; }
          await wait(RETRY_MS[i]);
        }
      }
    }
    sending = false;
  }

  function sendUtterance(text, { uid = null, provisional = false, heardMs = null, speaker = "unknown" } = {}) {
    // まだ送っていない同じ発話の暫定は、新しい文字に置き換わるので捨てる
    for (let i = queue.length - 1; i >= 0; i--) {
      if (uid && queue[i].body.uid === uid && queue[i].body.provisional) queue.splice(i, 1)[0].done();
    }
    const body = { text: text.slice(-MAX_TEXT), speaker, provisional };
    if (uid) body.uid = uid;
    if (Number.isFinite(heardMs)) body.heard_ms = Math.min(Math.max(0, Math.round(heardMs)), 600000);
    return new Promise((done, fail) => { queue.push({ body, done, fail }); drain(); });
  }

  // 状態を受け取り続ける。切れたら、間隔を延ばしながらつなぎ直す。つなぐたびに、最新の状態がまるごと届く。
  function subscribe({ onView, onLink, onError }) {
    // タイマーの初期値を null にすると、AIUI の clearTimeout がエラーになる
    let closed = false, conn = null, timer = 0, watchdog = 0, delay = RECONNECT_MIN_MS;

    const retry = () => {
      clearTimeout(watchdog);
      clearTimeout(timer);
      conn?.close();
      conn = null;
      if (closed) return;
      onLink?.(false);
      timer = setTimeout(open, delay);
      delay = Math.min(delay * 2, RECONNECT_MAX_MS);
    };

    function open() {
      let current = true; // 閉じた接続から遅れて届くイベントを、無視する
      const alive = () => { clearTimeout(watchdog); watchdog = setTimeout(lost, SILENCE_MS); };
      const lost = () => { if (current) { current = false; retry(); } };
      alive();
      conn = openEvents(`${base}/events`, {
        headers: auth,
        onAlive: () => current && alive(),
        onData: (data) => {
          if (!current || closed) return;
          alive();
          delay = RECONNECT_MIN_MS;
          onLink?.(true);
          onView(JSON.parse(data));
        },
        onClose: (status = 0) => {
          if (!current) return;
          if (status === 401 || status === 404) { // 設定の誤り。つなぎ直しても直らない
            current = false;
            close();
            onLink?.(false);
            onError?.(new ApiError(status, status === 401 ? "unauthorized" : "not found"));
            return;
          }
          lost();
        },
      });
    }

    function close() {
      closed = true;
      clearTimeout(timer);
      clearTimeout(watchdog);
      conn?.close();
    }
    open();
    // reconnect: アプリが裏から戻ったときなどに、待たずにつなぎ直す
    return { close, reconnect() { if (!closed) { delay = 0; retry(); delay = RECONNECT_MIN_MS; } } };
  }

  return {
    sendUtterance,
    subscribe,
    newConversation: () => post("reset"),
    sttKey: () => post("stt-key", { provider: sttProvider }),
  };
}
