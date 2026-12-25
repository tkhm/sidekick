// 共通部品の入口。機種別の接続部分は、これに「マイク」と「描画」をつなぐだけにする。
//
//   const app = createSidekick({ config, token, screen: SCREENS.even, onFrame: (f) => 描く });
//   app.start();  マイクの音声を app.sendAudio(pcm) に渡す
//   app.stop();   app.newConversation();   app.resume();  裏から戻ったとき   app.close();
//
// onFrame には、画面1枚分が { lines: [{ role: "body" | "status", text }], notice } で届く。
import { createApi } from "./api.js";
import { buildDisplay, errorText } from "./display.js";
import { layoutCards, statusLine } from "./layout.js";
import { createStt } from "./stt.js";

export function createSidekick({ config, token, screen, onFrame, onInterim, onUtterance, onListening, platform = {} }) {
  const api = createApi({ serverUrl: config.serverUrl, sttProvider: config.sttProvider, token, ...platform });
  let view = null, linkLost = false, apiError = "", sttError = "";

  function render() {
    const d = buildDisplay(view, { linkLost, error: apiError || sttError });
    onFrame({ lines: [...layoutCards(d.cards, screen), { role: "status", text: statusLine(d.status, screen) }], notice: d.notice });
  }

  const stt = createStt({
    provider: config.sttProvider,
    languages: config.languages,
    getKey: api.sttKey,
    WebSocket: platform.WebSocket,
    onInterim,
    onUtterance(text, opt) {
      onUtterance?.(text, opt);
      api.sendUtterance(text, opt).catch((e) => {
        if (opt.provisional) return; // 次の暫定か確定で補われる
        apiError = errorText(e.code);
        render();
      });
    },
    onState(state) {
      if (state === "listening" && sttError) { sttError = ""; render(); }
      onListening?.(state);
    },
    onError({ code, fatal }) {
      if (!fatal && code === "stt_closed") return; // すぐつなぎ直す。続くときは、つながらない側のエラーが出る
      sttError = errorText(code);
      render();
    },
  });

  const events = api.subscribe({
    onView(v) { view = v; apiError = ""; render(); },
    onLink(ok) { if (linkLost === ok) { linkLost = !ok; render(); } },
    onError(e) { apiError = errorText(e.code); render(); },
  });

  return {
    start: stt.start,
    stop: stt.stop,
    sendAudio: stt.sendAudio,
    sendText: (text) => api.sendUtterance(text),
    newConversation: api.newConversation,
    setScreen(next) { screen = next; render(); },
    resume() { events.reconnect(); stt.reconnect(); },
    async close() { await stt.stop(); events.close(); },
  };
}
