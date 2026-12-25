// STT 接続: 一時キーを得て、事業者の WebSocket に音声(PCM 16 kHz・16 bit・モノラル)を直接流し、発話として返す。
// 音声は Sidekick のサーバーを通らない(ADR-G01)。マイクの開始・停止は、機種別の接続部分が受け持つ。
import { soniox } from "./soniox.js";
import { UtteranceBuilder } from "./utterance.js";

export const PROVIDERS = { soniox };
const BYTES_PER_SEC = 32000;
const MAX_BUFFER_BYTES = 10 * BYTES_PER_SEC; // つながるまでの音声をためる長さ。超えたら、古い方から捨てる
const CONNECT_TIMEOUT_MS = 15000;
const KEEPALIVE_MS = 5000;
const FINISH_TIMEOUT_MS = 3000;
const RECONNECT_MIN_MS = 500;
const RECONNECT_MAX_MS = 15000;

/**
 * getKey(): サーバーから一時キーを得る(api.sttKey)。1つのキーは1回の接続にしか使えないので、つなぐたびに呼ぶ。
 * onState("connecting" | "listening" | "stopped") / onError({ code, fatal }): fatal なら、止まっている。
 */
export function createStt({
  provider = "soniox", getKey, languages = ["ja"], onUtterance, onInterim, onState, onError,
  WebSocket = globalThis.WebSocket, now = Date.now,
}) {
  const p = PROVIDERS[provider];
  if (!p) throw new Error(`未対応の STT 事業者: ${provider}`);
  const builder = new UtteranceBuilder({ onUtterance, onInterim, now });
  let ws = null, ready = false, want = false, gen = 0, delay = RECONNECT_MIN_MS;
  let buffer = [], buffered = 0, lastSent = 0, timer = 0, finished = null;

  const ticker = { id: 0 }; // timer と同じく null にしない(AIUI の clearInterval がエラーになる)
  const stopTimers = () => { clearTimeout(timer); clearInterval(ticker.id); };

  // いまの接続を捨てる。聞いた途中の文字は、確定として残す
  function drop() {
    gen += 1; // 古い接続から遅れて届くイベントを、無視する
    stopTimers();
    const old = ws;
    ws = null;
    ready = false;
    try { old?.close(); } catch { /* 既に閉じている */ }
    builder.end();
  }

  function halt() {
    want = false;
    drop();
    buffer = [];
    buffered = 0;
    onState?.("stopped");
  }

  function fail(code, fatal) {
    onError?.({ code, fatal });
    if (fatal) return halt();
    drop();
    onState?.("connecting");
    timer = setTimeout(connect, delay);
    delay = Math.min(delay * 2, RECONNECT_MAX_MS);
  }

  async function connect() {
    const mine = ++gen;
    onState?.("connecting");
    let key;
    try {
      key = await getKey();
    } catch (e) {
      // 届かないときと、事業者側の一時的な失敗だけ、やり直す。設定の誤りと回数の上限(429)は、やり直しても直らない
      if (mine === gen) fail(e.code || "stt_key", !(e.retryable && e.code !== "stt_not_configured" && e.code !== "stt_auth"));
      return;
    }
    if (mine !== gen) return;
    const sock = ws = new WebSocket(p.url, p.protocols(key.api_key));
    sock.binaryType = "arraybuffer";
    timer = setTimeout(() => mine === gen && fail("stt_timeout", false), CONNECT_TIMEOUT_MS);
    sock.addEventListener("open", () => {
      if (mine !== gen) return;
      clearTimeout(timer);
      sock.send(p.start({ languages }));
      ready = true;
      for (const b of buffer) sock.send(b);
      buffer = [];
      buffered = 0;
      lastSent = now();
      ticker.id = setInterval(() => {
        if (now() - lastSent >= KEEPALIVE_MS) { sock.send(p.keepalive); lastSent = now(); }
      }, KEEPALIVE_MS);
      onState?.("listening");
    });
    sock.addEventListener("message", (e) => {
      if (mine !== gen) return;
      for (const ev of p.parse(e.data)) {
        if (ev.type === "error") return finished ? finished() : fail(ev.code, ev.fatal);
        if (ev.type === "expired") { // つながるまでの音声は、ためておいて送る
          if (finished) return finished();
          drop();
          return void connect();
        }
        delay = RECONNECT_MIN_MS; // 結果が届いたので、次に切れたときは、すぐつなぎ直す
        if (ev.type === "text") builder.update(ev.final, ev.interim);
        else if (ev.type === "end") builder.end();
        else if (ev.type === "finished") return finished ? finished() : fail("stt_closed", false);
      }
    });
    // error のあとには close が続くので、close だけを見る
    sock.addEventListener("close", () => { if (mine === gen) finished ? finished() : fail("stt_closed", false); });
  }

  return {
    start() {
      if (want) return;
      want = true;
      delay = RECONNECT_MIN_MS;
      connect();
    },

    /** PCM(16 kHz・16 bit・モノラル)を渡す。つながる前の分は、ためておいて、つながったら送る。 */
    sendAudio(chunk) {
      if (!want || finished) return;
      if (ready) { ws.send(chunk); lastSent = now(); return; }
      const copy = chunk instanceof ArrayBuffer ? chunk.slice(0) : new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength).slice().buffer;
      buffer.push(copy); // 呼び出し側が、同じ領域を使い回すことがあるので、写しを持つ
      buffered += copy.byteLength;
      while (buffered > MAX_BUFFER_BYTES) buffered -= buffer.shift().byteLength;
    },

    /** 止める。残りの結果を少し待ってから閉じる。 */
    async stop() {
      if (!want || finished) return;
      if (ready) {
        await new Promise((ok) => {
          finished = ok;
          setTimeout(ok, FINISH_TIMEOUT_MS);
          try { ws.send(p.finish); } catch { ok(); }
        });
        finished = null;
      }
      halt();
    },

    /** アプリが裏から戻ったときなどに、待たずにつなぎ直す。 */
    reconnect() {
      if (!want || finished) return;
      drop();
      delay = RECONNECT_MIN_MS;
      connect();
    },
  };
}
