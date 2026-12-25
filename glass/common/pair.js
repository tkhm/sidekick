// 端末の登録: サーバーから受け取ったコードを画面に出し、登録ページで入力されるのを待つ。
import { ApiError } from "./api.js";

const POLL_MS = 3000;

/**
 * 登録が済んだら、保存して createSidekick に渡すトークンを返す。
 * onCode(code) は、コードが変わるたびに呼ぶ(10分で切れるので、そのたびに取り直す)。signal で中断できる。
 */
export async function pair({ serverUrl, onCode, signal, fetch = globalThis.fetch.bind(globalThis), wait = (ms) => new Promise((ok) => setTimeout(ok, ms)) }) {
  const url = `${serverUrl.replace(/\/+$/, "")}/glass/api/pair`;

  async function call(method, headers = {}) {
    let r;
    try {
      r = await fetch(url, { method, headers, cache: "no-store" });
    } catch {
      throw new ApiError(0, "network");
    }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new ApiError(r.status, data.error);
    return data;
  }

  for (;;) {
    const { token, code } = await call("POST");
    onCode(code);
    for (;;) {
      await wait(POLL_MS);
      if (signal?.aborted) throw new ApiError(0, "aborted");
      let state;
      try {
        ({ state } = await call("GET", { Authorization: `Bearer ${token}` }));
      } catch (e) {
        if (e.retryable || e.status === 429) continue; // 圏外や混雑。同じコードのまま待つ
        throw e;
      }
      if (state === "ready") return token;
      if (state === "expired") break;
    }
  }
}
