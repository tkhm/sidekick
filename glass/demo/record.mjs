// 台本の発話を、動いているサーバーに実際の間隔で送り、返ってきた状態と時刻を記録する。
//   GLASS_TOKEN=... node record.mjs 出力.json [--script 台本.json] [--server http://127.0.0.1:8000]
// 始めるときに会話を新しくするので、送り先の会話の履歴は消える。
import { readFile, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { createApi } from "../common/api.js";
import { UtteranceBuilder } from "../common/utterance.js";
import { CHARS_PER_SEC, lineEnd } from "./player.js";

const QUIET_SEC = 8; // 最後の発話のあと、これだけ動きがなければ終わる
const MAX_WAIT_SEC = 90;

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    script: { type: "string", default: resolve(dirname(fileURLToPath(import.meta.url)), "script.json") },
    server: { type: "string", default: "http://127.0.0.1:8000" },
  },
});
if (!positionals[0] || !process.env.GLASS_TOKEN) {
  console.error("使い方: GLASS_TOKEN=... node record.mjs 出力.json [--script 台本.json] [--server URL]");
  process.exit(1);
}
const wait = (sec) => new Promise((ok) => setTimeout(ok, Math.max(0, sec) * 1000));
const script = JSON.parse(await readFile(values.script, "utf8"));
const lines = script.lines.toSorted((a, b) => a.at - b.at);

const api = createApi({ serverUrl: values.server, token: process.env.GLASS_TOKEN });
await api.newConversation();

let began = performance.now(), changedAt = 0;
const now = () => (performance.now() - began) / 1000;
const views = [];
let problem = "";
const events = await new Promise((ok, fail) => {
  const sub = api.subscribe({
    onView(view) {
      if (!views.length) { began = performance.now(); setTimeout(() => ok(sub)); }
      changedAt = now();
      views.push({ at: Number(changedAt.toFixed(2)), view });
      if (view.error) problem = view.error;
    },
    onLink(up) { if (!up) problem = "サーバーとの接続が切れた"; },
    onError: fail,
  });
  setTimeout(() => fail(new Error("サーバーから状態が届かない")), 10000).unref();
});

// 実際のアプリと同じ条件で、話している途中の文字も送る
const sending = [];
let speaker = "unknown";
const builder = new UtteranceBuilder({
  onUtterance: (text, o) => sending.push(api.sendUtterance(text, { ...o, speaker }).catch((e) => { problem = `発話を送れない (${e.code})`; })),
});
for (const line of lines) {
  speaker = line.speaker;
  const chars = [...line.text];
  await wait(line.at - now());
  for (let n = 1; n < chars.length; n++) {
    await wait(line.at + n / CHARS_PER_SEC - now());
    builder.update("", chars.slice(0, n).join(""));
  }
  await wait(lineEnd(line) - now());
  builder.update(line.text, "");
  builder.end();
  console.log(`${now().toFixed(1)}秒 ${line.text}`);
}
await Promise.all(sending);
const spoken = now();
const busy = () => views.at(-1).view.status === "processing";
while (now() - spoken < MAX_WAIT_SEC && (busy() || now() - Math.max(spoken, changedAt) < QUIET_SEC)) await wait(0.5);
events.close();

const cards = views.flatMap((v) => v.view.cards);
if (busy()) problem ||= "調べ終わる前に時間切れになった";
if (!cards.length) problem ||= "カードが1件も出なかった";
if (cards.some((c) => c.summary.includes("【モック】"))) problem ||= "サーバーがモックで動いている(ANTHROPIC_API_KEY を設定する)";
if (problem) {
  console.error(`記録を保存しない: ${problem}`);
  process.exit(1);
}
await writeFile(positionals[0], `${JSON.stringify({ title: script.title, source: "server", lines, views }, null, 1)}\n`);
console.log(`${positionals[0]} に保存した`);
