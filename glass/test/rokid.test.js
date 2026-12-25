// Rokid の接続部分のうち、AIUI がなくても確かめられるもの。
import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { createControls } from "../rokid/app/lib/controls.js";
import { createPcm16 } from "../rokid/app/lib/pcm.js";

function wav(samples, { rate = 16000, channels = 1, size = samples.length * 2 } = {}) {
  const buffer = new ArrayBuffer(44 + samples.length * 2), v = new DataView(buffer);
  const text = (at, s) => [...s].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF"); text(8, "WAVEfmt "); text(36, "data");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, channels, true); v.setUint32(24, rate, true); v.setUint16(34, 16, true); v.setUint32(40, size, true);
  samples.forEach((s, i) => v.setInt16(44 + i * 2, s, true));
  return buffer;
}
const ints = (buffer) => [...new Int16Array(buffer)];

test("音声: 16 kHz はそのまま、48 kHz は平均して3分の1に間引く", () => {
  assert.deepEqual(ints(createPcm16()(wav([1, -2, 3]))), [1, -2, 3]);
  assert.deepEqual(ints(createPcm16()(wav([1, 2, 3, -3, -6, -9], { rate: 48000 }))), [2, -6]);
  assert.deepEqual(ints(createPcm16()(wav([10, 20, 30, 50], { channels: 2 }))), [15, 40]);
});

test("音声: 断片に分かれても、ヘッダーが最初だけでも、結果は変わらない", () => {
  const all = Array.from({ length: 441 }, (_, i) => Math.round(9000 * Math.sin(i / 9)));
  const whole = ints(createPcm16()(wav(all, { rate: 44100 })));
  assert.equal(whole.length, 160);
  const each = createPcm16();
  assert.deepEqual([all.slice(0, 100), all.slice(100, 101), all.slice(101)].flatMap((s) => ints(each(wav(s, { rate: 44100 })))), whole);
  const first = createPcm16();
  const raw = (s) => Int16Array.from(s).buffer;
  assert.deepEqual([...ints(first(wav(all.slice(0, 100), { rate: 44100, size: 0 }))), ...ints(first(raw(all.slice(100))))], whole);
});

test("操作: スワイプのあとのタップだけが、新しい会話にする", () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  let time = 0;
  const log = [];
  const c = createControls({ onToggle: () => log.push("toggle"), onNew: () => log.push("new"), onChange() {}, now: () => time });
  c.shown();
  assert.equal(c.keyUp("Enter"), true); // 開いた直後に遅れて届いたタップ
  time = 1000;
  c.keyUp("Enter");
  assert.deepEqual(log, ["toggle"]);
  c.keyUp("ArrowDown"); c.keyUp("ArrowDown");
  assert.ok(c.confirming());
  c.keyUp("Enter");
  assert.deepEqual(log, ["toggle", "new"]);
  c.keyUp("ArrowUp");
  mock.timers.tick(4000);
  assert.ok(!c.confirming());
  c.keyUp("Enter");
  assert.deepEqual(log, ["toggle", "new", "toggle"]);
  assert.equal(c.keyUp("Backspace"), false); // 終了は、グラスの既定の動作のまま
  mock.timers.reset();
});
