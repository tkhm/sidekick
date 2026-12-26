// Rokid の接続部分のうち、AIUI がなくても確かめられるもの。
import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { createControls } from "../rokid/app/lib/controls.js";
import { createPcm16 } from "../rokid/app/lib/pcm.js";
import { register } from "../rokid/app/lib/register.js";
import { errorText } from "../common/display.js";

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

test("登録: コードを出して待ち、届かないときはやり直し、対応していないサーバーと中断では null を返す", async () => {
  const run = async (results, signal = { aborted: false }) => {
    const shown = [];
    const pair = async ({ onCode }) => {
      const r = results.shift();
      if (r.code) onCode(r.code);
      if (r.abort) signal.aborted = true;
      if (r.error) throw Object.assign(new Error(), r.error);
      return r.token;
    };
    const token = await register({ pair, errorText, serverUrl: "", signal, onShow: (v) => shown.push([v.code, v.status]), wait: async () => {} });
    return { token, shown };
  };
  assert.deepEqual(await run([{ error: { status: 0, code: "network" } }, { error: { status: 500, code: "http_500" } }, { code: "ABCD-2345", token: "t" }]), {
    token: "t",
    shown: [["", "接続中"], ["", "サーバーに届きません"], ["", "サーバーのエラーです"], ["ABCD-2345", "登録を待っています"]],
  });
  assert.deepEqual(await run([{ error: { status: 404, code: "http_404" } }]), { token: null, shown: [["", "接続中"], ["", "このサーバーではコードで登録できません"]] });
  assert.deepEqual(await run([{ code: "ABCD-2345", abort: true, error: { status: 0, code: "aborted" } }]), { token: null, shown: [["", "接続中"], ["ABCD-2345", "登録を待っています"]] });
});
