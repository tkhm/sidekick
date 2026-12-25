// 作ったアプリを配信し、公式シミュレーターで開く。start.mjs と check-simulator.mjs で使う。
import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createServer, request } from "node:http";
import { createRequire } from "node:module";
import { extname, join, normalize } from "node:path";

const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8" };

/** automation を渡すと、/ にグラスの画面を見るページを出し、/sim/ をシミュレーターの自動操作につなぐ。 */
export function serve(root, port, { automation } = {}) {
  const server = createServer(async (req, res) => {
    const path = normalize(decodeURIComponent(new URL(req.url, "http://x").pathname));
    if (automation && path === "/") {
      res.writeHead(200, { "content-type": TYPES[".html"] });
      return res.end(await readFile(join(import.meta.dirname, "viewer.html")));
    }
    if (automation && path.startsWith("/sim/")) {
      const up = request({ host: "127.0.0.1", port: automation, path: path.replace("/sim/", "/api/"), method: req.method, headers: req.headers }, (r) => {
        res.writeHead(r.statusCode, r.headers);
        r.pipe(res);
      });
      up.on("error", () => { if (!res.headersSent) res.writeHead(502); res.end(); });
      return req.pipe(up);
    }
    const body = path.includes("..") ? null : await readFile(join(root, path)).catch(() => null);
    res.writeHead(body ? 200 : 404, { "content-type": TYPES[extname(path)] ?? "application/octet-stream", "cache-control": "no-store" });
    res.end(body);
  });
  return new Promise((ok, fail) => server.once("error", fail).listen(port, "127.0.0.1", () => ok(server)));
}

/** 公式シミュレーターの本体を直接起動する(公式の起動スクリプト経由では、止めたときに本体が残る)。 */
export function simulator(args, options) {
  const name = process.platform === "win32" ? "evenhub-simulator.exe" : "evenhub-simulator";
  const wrapper = createRequire(createRequire(import.meta.url).resolve("@evenrealities/evenhub-simulator/package.json"));
  return spawn(wrapper.resolve(`@evenrealities/sim-${process.platform}-${process.arch}/bin/${name}`), args, options);
}

export const headless = process.platform === "linux" && !process.env.DISPLAY && !process.env.WAYLAND_DISPLAY;

/** 画面のない環境(SSH など)で使う、仮想の画面。DISPLAY の値と、止める関数を返す。 */
export function virtualDisplay() {
  return new Promise((ok, fail) => {
    const x = spawn("Xvfb", ["-displayfd", "3", "-screen", "0", "1280x1000x24", "-nolisten", "tcp"], { stdio: ["ignore", "ignore", "ignore", "pipe"] });
    x.once("error", () => fail(new Error("画面がないので、仮想の画面が要る。sudo apt install xvfb で入れる")));
    x.once("exit", (code) => fail(new Error(`仮想の画面(Xvfb)を起動できない(終了コード ${code})`)));
    x.stdio[3].once("data", (d) => ok({ display: `:${String(d).trim()}`, close: () => x.kill() }));
  });
}
