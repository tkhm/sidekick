// 台本(または記録)を、時刻を進めながら再生する。グラスに出す文と割り付けは、実際の共通部品が決める。
// 時刻は呼ぶ側が渡すので、実時間でも、1コマずつの撮影でも、同じ結果になる。
import { SCREENS } from "../common/layout.js";
import { createSidekick } from "../common/sidekick.js";

export const CHARS_PER_SEC = 8; // 話す速さの目安
const READ_SEC = 5; // 最後のカードを読む時間
const SHOWN_SEC = 3; // カードが出たことを見せる時間

export const lineEnd = (line) => line.at + [...line.text].length / CHARS_PER_SEC;

export function createPlayer(run, { device }) {
  const views = [...run.views].sort((a, b) => a.at - b.at);
  const talkEnd = Math.max(...run.lines.map(lineEnd)), lastView = views.at(-1).at;
  let link = null, view = null, frame = null, next = 0;
  let startedAt = null, overlapped = false, took = null, shownAt = -Infinity, newest = null, time = 0;

  const app = createSidekick({
    config: { serverUrl: "http://demo.invalid" },
    token: "",
    screen: SCREENS[device],
    onFrame(f) { frame = f; },
    platform: {
      fetch: () => Promise.reject(new Error("デモはサーバーにつながない")),
      openEvents: (_url, handlers) => { link = handlers; return { close() {} }; },
    },
  });

  /** 時刻 t(秒)まで進め、その時点の画面の中身を返す。t は戻せない。 */
  function step(t) {
    time = t;
    link.onAlive(); // 撮影に時間がかかっても、接続が切れた扱いにしない
    for (; next < views.length && views[next].at <= t; next++) {
      view = views[next].view;
      link.onData(JSON.stringify(view));
      const id = view.cards[0]?.id;
      if (id && id !== newest) {
        newest = id;
        shownAt = t;
        took = startedAt == null || overlapped ? null : views[next].at - startedAt;
        overlapped = true; // 別の解析が続いていると、次のカードをいつ調べ始めたかは分からない
      }
      if (view.status !== "processing") { startedAt = null; overlapped = false; }
      else startedAt ??= views[next].at;
    }
    return {
      frame,
      lines: run.lines.filter((l) => l.at <= t).map((l) => {
        const chars = [...l.text], n = Math.floor((t - l.at) * CHARS_PER_SEC);
        return { speaker: l.speaker, text: chars.slice(0, n).join(""), done: n >= chars.length };
      }).filter((l) => l.text),
      hearing: t < talkEnd,
      researching: view?.status === "processing",
      query: view?.checking.join("、") ?? "",
      shown: t - shownAt < SHOWN_SEC,
      took, // 調べ始めてから、いまのカードが出るまでの秒数
    };
  }

  return {
    step,
    /** 会話と応答が済み、最後のカードを読む時間も過ぎた。 */
    get done() { return time >= Math.max(talkEnd + 2, lastView + READ_SEC); },
    close: () => app.close(),
  };
}
