// 撮影の共通部分: デモの画面をブラウザで開き、コマを MP4 と GIF にする。ffmpeg が要る。
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, readFile } from "node:fs/promises";
import { dirname, extname, resolve, sep } from "node:path";
import { chromium } from "playwright";

export const FPS = 30;
const GIF_WIDTH = 960;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json", ".css": "text/css" };

const root = resolve(import.meta.dirname, "..");

export const launch = () => chromium.launch({ executablePath: process.env.CHROMIUM || undefined });

/** デモの画面を開く。サーバーを立てず、glass/ のファイルだけを渡す。files は、URL のパス → 代わりに渡すファイル。 */
export async function openStage(browser, path, files = {}) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  page.on("pageerror", (e) => console.error(e.message));
  await page.route("http://demo.invalid/**", async (route) => {
    const path = decodeURIComponent(new URL(route.request().url()).pathname);
    const file = files[path] ?? resolve(root, `.${path}`);
    if (!files[path] && !file.startsWith(root + sep)) return route.abort();
    try {
      await route.fulfill({ body: await readFile(file), contentType: TYPES[extname(file)] ?? "application/octet-stream" });
    } catch {
      await route.fulfill({ status: 404, body: "" });
    }
  });
  await page.goto(`http://demo.invalid${path}`);
  await page.evaluate(() => document.fonts.ready);
  return page;
}

function ffmpeg(args, stdin = "ignore") {
  const p = spawn("ffmpeg", ["-y", "-loglevel", "error", ...args], { stdio: [stdin, "inherit", "inherit"] });
  const done = new Promise((ok, fail) => {
    p.on("error", fail);
    p.on("close", (code) => (code ? fail(new Error(`ffmpeg が終了コード ${code} で止まった`)) : ok()));
  });
  return { stdin: p.stdin, done };
}

/** out(拡張子なし)に書く。add(png) で1コマ足し、finish() で MP4 と GIF ができる。 */
export async function createVideo(out) {
  await mkdir(dirname(out), { recursive: true });
  const mp4 = ffmpeg(["-f", "image2pipe", "-c:v", "png", "-framerate", String(FPS), "-i", "-",
    "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", `${out}.mp4`], "pipe");
  mp4.done.catch(() => {}); // 失敗は、下の await で受ける
  mp4.stdin.on("error", () => {});
  let frames = 0;
  return {
    async add(png) {
      frames += 1;
      if (!mp4.stdin.write(png)) await Promise.race([once(mp4.stdin, "drain"), mp4.done]);
    },
    async finish() {
      mp4.stdin.end();
      await mp4.done;
      console.log(`${out}.mp4 (${Math.round(frames / FPS)}秒)`);
      await ffmpeg(["-i", `${out}.mp4`, "-filter_complex",
        `fps=10,scale=${GIF_WIDTH}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=64[p];[b][p]paletteuse=dither=none:diff_mode=rectangle`,
        `${out}.gif`]).done;
      console.log(`${out}.gif`);
    },
  };
}
