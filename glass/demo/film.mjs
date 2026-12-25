// デモの画面を1コマずつ撮り、MP4 と GIF にする。ffmpeg が要る。
//   node film.mjs [台本か記録.json] [--device even|rokid] [--out 出力先(拡張子なし)]
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, readFile } from "node:fs/promises";
import { dirname, extname, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { chromium } from "playwright";

const FPS = 30;
const MAX_SEC = 300; // 終わらない台本の歯止め
const GIF_WIDTH = 960;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json" };

const here = dirname(fileURLToPath(import.meta.url));
const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: { device: { type: "string", default: "even" }, out: { type: "string" } },
});
if (!["even", "rokid"].includes(values.device)) throw new Error("--device は even か rokid");
const run = resolve(positionals[0] ?? `${here}/script.json`);
const out = resolve(values.out ?? `${here}/out/${values.device}`);

function ffmpeg(args, stdin = "ignore") {
  const p = spawn("ffmpeg", ["-y", "-loglevel", "error", ...args], { stdio: [stdin, "inherit", "inherit"] });
  const done = new Promise((ok, fail) => {
    p.on("error", fail);
    p.on("close", (code) => (code ? fail(new Error(`ffmpeg が終了コード ${code} で止まった`)) : ok()));
  });
  return { stdin: p.stdin, done };
}

await mkdir(dirname(out), { recursive: true });

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  page.on("pageerror", (e) => console.error(e.message));
  // サーバーを立てず、glass/ のファイルと、選んだ台本だけを渡す
  const root = resolve(here, "..");
  await page.route("**/*", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const file = path === "/demo/run.json" ? run : resolve(root, `.${decodeURIComponent(path)}`);
    if (file !== run && !file.startsWith(root + sep)) return route.abort();
    try {
      await route.fulfill({ body: await readFile(file), contentType: TYPES[extname(file)] ?? "application/octet-stream" });
    } catch {
      await route.fulfill({ status: 404, body: "" });
    }
  });
  await page.goto(`http://demo.invalid/demo/index.html?film&run=run.json&device=${values.device}`);
  await page.waitForFunction(() => window.film);
  await page.evaluate(() => document.fonts.ready);

  const video = ffmpeg(["-f", "image2pipe", "-c:v", "png", "-framerate", String(FPS), "-i", "-",
    "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", `${out}.mp4`], "pipe");
  video.done.catch(() => {}); // 失敗は、下の await で受ける
  video.stdin.on("error", () => {});
  let shot = null, frames = 0;
  for (let more = true; more; frames++) {
    if (frames > MAX_SEC * FPS) throw new Error(`${MAX_SEC}秒を超えた`);
    const state = await page.evaluate((t) => window.film(t), frames / FPS);
    more = state.more;
    if (state.changed) shot = await page.screenshot();
    if (!video.stdin.write(shot)) await Promise.race([once(video.stdin, "drain"), video.done]);
  }
  video.stdin.end();
  await video.done;
  console.log(`${out}.mp4 (${Math.round(frames / FPS)}秒)`);
} finally {
  await browser.close();
}

await ffmpeg(["-i", `${out}.mp4`, "-filter_complex",
  `fps=10,scale=${GIF_WIDTH}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse=dither=none:diff_mode=rectangle`,
  `${out}.gif`]).done;
console.log(`${out}.gif`);
