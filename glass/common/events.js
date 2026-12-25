// fetch で SSE を受け取る。ブラウザ標準の EventSource はヘッダーを付けられず、トークンを URL に入れることになるので使わない。
// 応答を逐次読めない環境では、同じ形の関数を作って createApi の openEvents に渡す。

/** 届いた文字を行に分け、data: をまとめて onData に渡す。 */
export function sseParser(onData) {
  let buf = "", data = [];
  return (chunk) => {
    buf += chunk;
    const lines = buf.split("\n");
    buf = lines.pop();
    for (const raw of lines) {
      const line = raw.replace(/\r$/, "");
      if (line === "") {
        if (data.length) onData(data.join("\n"));
        data = [];
      } else if (line.startsWith("data:")) {
        data.push(line.slice(5).replace(/^ /, ""));
      }
    }
  };
}

/** onClose には、HTTP のエラーならそのステータスを、切断なら 0 を渡す。init は、機種に固有の fetch の設定。 */
export function openFetchEvents(url, { headers, onAlive, onData, onClose, init }) {
  const abort = new AbortController();
  (async () => {
    try {
      const r = await fetch(url, { ...init, headers: { ...headers, Accept: "text/event-stream" }, signal: abort.signal, cache: "no-store" });
      if (!r.ok || !r.body) return onClose(r.ok ? 0 : r.status);
      const reader = r.body.getReader(), decoder = new TextDecoder(), feed = sseParser(onData);
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        onAlive?.();
        feed(decoder.decode(value, { stream: true }));
      }
    } catch { /* 切断、または close() */ }
    onClose(0);
  })();
  return { close: () => abort.abort() };
}
