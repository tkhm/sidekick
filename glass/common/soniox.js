// Soniox のリアルタイム API との違いを閉じ込める(https://docs.soniox.com/api-reference/stt/websocket-api)。
// 事業者を足すときは、同じ形のオブジェクトを作り、stt.js の PROVIDERS に登録する。

export const soniox = {
  url: "wss://stt-rt.soniox.com/transcribe-websocket",
  // キーは、サブプロトコルの2つ目に入れる。開始メッセージの api_key は 2027-01-15 に廃止されるので使わない
  protocols: (key) => ["soniox-api-key", key],
  start: ({ languages }) => JSON.stringify({
    model: "stt-rt-v6",
    audio_format: "pcm_s16le",
    sample_rate: 16000,
    num_channels: 1,
    language_hints: languages,
    enable_endpoint_detection: true, // 発話の切れ目で <end> が届く
  }),
  keepalive: JSON.stringify({ type: "keepalive" }), // 音声を送らないまま20秒たつと、切られる
  finish: "", // 空の文字列で終わりを伝えると、残りの結果と finished が届く

  /** 届いた1件を [{ type: "text", final, interim } | { type: "end" } | { type: "finished" } | { type: "expired" } | { type: "error", ... }] にする。 */
  parse(raw) {
    const m = JSON.parse(raw);
    if (m.error_code) {
      // キーに付けた時間の上限(サーバーの KEY_SESSION_SEC)。次のキーで続ける
      if (m.error_code === 403 && /session duration limit/i.test(m.error_message ?? "")) return [{ type: "expired" }];
      // 400(要求の誤り)、402(残高・予算切れ)は、つなぎ直しても直らない。
      return [{ type: "error", code: `soniox_${m.error_code}`, fatal: m.error_code === 400 || m.error_code === 402 }];
    }
    const out = [];
    let final = "", interim = "";
    for (const t of m.tokens ?? []) {
      if (t.text === "<end>" || t.text === "<fin>") {
        out.push({ type: "text", final, interim: "" }, { type: "end" });
        final = interim = "";
      } else if (t.is_final) final += t.text;
      else interim += t.text;
    }
    if (m.finished) out.push({ type: "finished" });
    else if (final || interim || !out.length) out.push({ type: "text", final, interim });
    return out;
  },
};
