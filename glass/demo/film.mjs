// デモの画面を1コマずつ撮り、MP4 と GIF にする。ffmpeg が要る。
//   node film.mjs [台本か記録.json] [--device even|rokid] [--out 出力先(拡張子なし)]
import { resolve } from "node:path";
import { parseArgs } from "node:util";
import { createVideo, FPS, launch, openStage } from "./video.mjs";

const MAX_SEC = 300; // 終わらない台本の歯止め

const here = import.meta.dirname;
const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: { device: { type: "string", default: "even" }, out: { type: "string" } },
});
if (!["even", "rokid"].includes(values.device)) throw new Error("--device は even か rokid");
const run = resolve(positionals[0] ?? `${here}/script.json`);

const browser = await launch();
try {
  const page = await openStage(browser, `/demo/index.html?film&run=run.json&device=${values.device}`, { "/demo/run.json": run });
  await page.waitForFunction(() => window.film);
  const video = await createVideo(resolve(values.out ?? `${here}/out/${values.device}`));
  let shot = null, frames = 0;
  for (let more = true; more; frames++) {
    if (frames > MAX_SEC * FPS) throw new Error(`${MAX_SEC}秒を超えた`);
    const state = await page.evaluate((t) => window.film(t), frames / FPS);
    more = state.more;
    if (state.changed) shot = await page.screenshot();
    await video.add(shot);
  }
  await video.finish();
} finally {
  await browser.close();
}
