// 手元で動かす: アプリを作り、配信し、公式シミュレーターで開く。引数は、そのままシミュレーターに渡す(--aid など)。
// 画面のない環境(SSH など)では、仮想の画面で起動し、グラスの画面をブラウザで見られるようにする。
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { build, readConfig } from "./build.mjs";
import { headless, serve, simulator, virtualDisplay } from "./serve.mjs";

const PORT = 5174, AUTOMATION_PORT = 9898;

const config = await readConfig();
const { app } = await build({ config });
await serve(app, PORT, headless ? { automation: AUTOMATION_PORT } : {});
// 毎回入れなくて済むように、手元のサーバーと同じ .env のトークンを渡す
const dotenv = await readFile(join(import.meta.dirname, "../../.env"), "utf8").catch(() => "");
const token = dotenv.match(/^GLASS_TOKEN=(.*)$/m)?.[1].trim().replace(/^(["'])(.*)\1$/, "$2") ?? "";
const url = `http://127.0.0.1:${PORT}/even/index.html${token ? `#token=${encodeURIComponent(token)}` : ""}`;
console.log(`サーバー: ${config.serverUrl}${token ? "" : "(.env に GLASS_TOKEN がないので、シミュレーターの画面で入れる)"}`);
const args = [url, ...process.argv.slice(2)], simEnv = { ...process.env };
console.log(`
  グラス       仮想  公式シミュレーター(この機器の中のアプリ)
  スマホ       仮想  同じシミュレーターの中の画面
  マイク       本物  この機器につないだもの(グラスのマイクの代わり)
  音声認識     本物  Soniox
  サーバー     本物  ${config.serverUrl}(ANTHROPIC_API_KEY がなければ、応答はモック)
`);
let screen = null;
if (headless) {
  screen = await virtualDisplay().catch((e) => { console.error(e.message); process.exit(1); });
  simEnv.DISPLAY = screen.display;
  args.push("--automation-port", String(AUTOMATION_PORT));
  console.log(`画面がないので、グラスの画面はブラウザで見る: http://localhost:${PORT}/
SSH でつないでいるなら、手元の端末で先に  ssh -L ${PORT}:127.0.0.1:${PORT} <この機器>  を実行しておく`);
}
const sim = simulator(args, { stdio: "inherit", env: simEnv });
sim.on("exit", (code) => { screen?.close(); process.exit(code ?? 1); });
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => sim.kill());
