// 共通部品の入口。機種別の接続部分は、これに「マイク」と「描画」をつなぐだけにする。
//
//   const app = createSidekick({ config, token, screen: SCREENS.even, onFrame: (f) => 描く });
//   app.start();  マイクの音声を app.sendAudio(pcm) に渡す
//   app.stop();   app.newConversation();   app.resume();  裏から戻ったとき   app.close();
//
// onFrame には、画面1枚分が { lines: [{ role: "body" | "status", text }], notice } で届く。
// stateText({ connecting, listening, stopped } の文)を渡すと、状態の行に聞き取りの状態も出す。
// onUnauthorized() は、トークンが使えないと分かったときに1回だけ呼ぶ。登録(pair.js)に戻る。
// onCards(cards) には、サーバーから状態が届くたびに、出典の url も入ったカードを渡す。
// 止まっているときと接続中は調べている語や話題より優先し、聞き取り中は、ほかに出すものがないときだけ出す。
import { createApi } from "./api.js";
import { buildDisplay, errorText } from "./display.js";
import { layoutCards, statusLine } from "./layout.js";
import { createStt } from "./stt.js";

export function createSidekick({ config, token, screen, onFrame, onInterim, onUtterance, onListening, onUnauthorized, onCards, stateText = {}, platform = {} }) {
  const api = createApi({ serverUrl: config.serverUrl, sttProvider: config.sttProvider, token, ...platform });
  let view = null, linkLost = false, apiError = "", sttError = "", deviceError = "", listening = "stopped", refused = false;

  function render() {
    const d = buildDisplay(view, { linkLost, error: apiError || sttError || deviceError });
    const state = stateText[listening] ?? "";
    const status = d.notice || (listening !== "listening" && state) || d.status || state;
    onFrame({ lines: [...layoutCards(d.cards, screen), { role: "status", text: statusLine(status, screen) }], notice: d.notice });
  }

  function checkToken(code) {
    if (code !== "unauthorized" || refused) return;
    refused = true;
    onUnauthorized?.();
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
        checkToken(e.code);
      });
    },
    onState(state) {
      const changed = listening !== state || (state === "listening" && sttError);
      listening = state;
      if (state === "listening") sttError = "";
      onListening?.(state);
      if (changed) render();
    },
    onError({ code, fatal }) {
      if (!fatal && code === "stt_closed") return; // すぐつなぎ直す。続くときは、つながらない側のエラーが出る
      sttError = errorText(code);
      render();
      checkToken(code);
    },
  });

  const events = api.subscribe({
    onView(v) { view = v; apiError = ""; render(); onCards?.(v.cards); },
    onLink(ok) { if (linkLost === ok) { linkLost = !ok; render(); } },
    onError(e) { apiError = errorText(e.code); render(); checkToken(e.code); },
  });

  return {
    start: stt.start,
    stop: stt.stop,
    sendAudio: stt.sendAudio,
    sendText: (text) => api.sendUtterance(text),
    newConversation: api.newConversation,
    setScreen(next) { screen = next; render(); },
    /** マイクなど、機種側の異常を状態の行に出す。空の文字列で消す。 */
    setDeviceError(text) { if (deviceError !== text) { deviceError = text; render(); } },
    resume() { events.reconnect(); stt.reconnect(); },
    async close() { await stt.stop(); events.close(); },
  };
}
