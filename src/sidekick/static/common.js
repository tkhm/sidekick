// 画面共通: 通信(発話の送信・状態の購読)と小さな DOM ヘルパー。
export const $ = (id) => document.getElementById(id);
export const SPEAKER = { self: "自分", other: "相手", unknown: "不明" };

export function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  e.append(...children);
  return e;
}

export function hostOf(u) {
  try { return new URL(u).hostname; } catch { return u; }
}

export async function send(text, speaker = "unknown", heardMs = null, { uid = null, provisional = false } = {}) {
  await fetch("/api/utterance", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text, speaker, provisional,
      ...(Number.isFinite(heardMs) ? { heard_ms: heardMs } : {}),
      ...(uid ? { uid } : {}),
    }),
  });
}

export const newConversation = () => fetch("/api/reset", { method: "POST" });

// サーバーは状態の全体(スナップショット)を送ってくる。受け取るたびに描き直せばよい。
export function subscribe(onSnapshot) {
  const es = new EventSource("/api/events");
  es.onmessage = (e) => onSnapshot(JSON.parse(e.data));
  return es;
}

export const isHttpUrl = (u) => typeof u === "string" && /^https?:\/\//.test(u);
