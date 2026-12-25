// デモの再生のテスト(費用なし)。実行: cd glass && npm test
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { createPlayer } from "../demo/player.js";

const script = JSON.parse(await readFile(new URL("../demo/script.json", import.meta.url), "utf8"));

for (const device of ["even", "rokid"]) {
  test(`台本を最後まで再生すると、すべてのカードが途切れずに1画面で出る (${device})`, async () => {
    const player = createPlayer(script, { device });
    const seen = new Set(), took = new Set();
    let t = 0;
    for (; !player.done && t < 300; t += 0.1) {
      const s = player.step(t);
      seen.add(s.frame.lines.filter((l) => l.role === "body").map((l) => l.text.replace(/^　/, "")).join(""));
      if (s.took != null) took.add(s.took.toFixed(1));
    }
    await player.close();
    assert.ok(t < 300);
    for (const { view } of script.views) {
      if (view.cards.length) assert.ok(seen.has(view.cards.map((c) => `・${c.title}：${c.summary}`).join("")), view.cards[0].title);
    }
    assert.deepEqual([...took], ["4.5"]); // 画面の説明(Web 版の実測の平均)と合っている
  });
}

test("話し終えるまでは、途中までの文字を出す", async () => {
  const player = createPlayer(script, { device: "even" });
  const [first] = script.lines;
  const s = player.step(first.at + 1);
  assert.equal(s.lines[0].text, [...first.text].slice(0, 8).join(""));
  assert.deepEqual([s.lines[0].done, s.hearing], [false, true]);
  await player.close();
});
