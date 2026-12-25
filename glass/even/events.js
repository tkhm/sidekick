// XMLHttpRequest で SSE を受け取る。形は ../common/events.js の openFetchEvents と同じ。
// WebKitGTK(Linux のシミュレーター)の fetch は、届いた1件の後ろ側を、次に何か届くまで渡さないことがある。
// そのままだと、カードが次の ping まで(最長15秒)出ない。XMLHttpRequest では起きない。iPhone での有無は未確認。
import { sseParser } from "../common/events.js";

export function openXhrEvents(url, { headers, onAlive, onData, onClose }, XHR = globalThis.XMLHttpRequest) {
  const xhr = new XHR(), feed = sseParser(onData);
  let read = 0, closed = false;
  const close = (status) => { if (!closed) { closed = true; onClose(status); } };
  xhr.open("GET", url);
  for (const [k, v] of Object.entries({ ...headers, Accept: "text/event-stream" })) xhr.setRequestHeader(k, v);
  xhr.onprogress = () => {
    if (closed || xhr.status !== 200) return;
    const text = xhr.responseText.slice(read);
    read += text.length;
    onAlive?.();
    feed(text);
  };
  xhr.onload = () => close(xhr.status === 200 ? 0 : xhr.status);
  xhr.onerror = () => close(0);
  xhr.send();
  return { close() { closed = true; xhr.abort(); } };
}
