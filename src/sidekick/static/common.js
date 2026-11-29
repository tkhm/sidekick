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

export const MAX_TEXT = 500; // 1回に送る文字の上限(超えたら、後ろ側だけを送る)

// 認証の期限切れ(401/403、またはログイン画面へのリダイレクト)なら、再読み込みしてログインし直す。
function authExpired(r) {
  if (r.type === "opaqueredirect" || r.status === 401 || r.status === 403) { location.reload(); return true; }
  return false;
}

export async function send(text, speaker = "unknown", heardMs = null, { uid = null, provisional = false } = {}) {
  text = text.slice(-MAX_TEXT);
  const r = await fetch("/api/utterance", {
    redirect: "manual",
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text, speaker, provisional,
      ...(Number.isFinite(heardMs) ? { heard_ms: heardMs } : {}),
      ...(uid ? { uid } : {}),
    }),
  });
  authExpired(r);
}

export const newConversation = async () => { authExpired(await fetch("/api/reset", { method: "POST", redirect: "manual" })); };

// サーバーは状態の全体(スナップショット)を送ってくる。受け取るたびに描き直せばよい。
// 切れたら onLink(false) を呼ぶ(ブラウザが自動で再接続する。ログインの期限切れなら、再読み込みする)。
export function subscribe(onSnapshot, onLink) {
  let es;
  const open = () => {
    es?.close();
    es = new EventSource("/api/events");
    es.onmessage = (e) => { onLink?.(true); onSnapshot(JSON.parse(e.data)); };
    es.onerror = async () => {
      onLink?.(false);
      try { authExpired(await fetch("/api/reset?probe=1", { method: "HEAD", redirect: "manual" })); } catch { /* 圏外など */ }
    };
  };
  open();
  return { reconnect: open };
}

export const isHttpUrl = (u) => typeof u === "string" && /^https?:\/\//.test(u);
