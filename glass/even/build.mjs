// アプリ一式を dist/app に作り、dist/app.json(Even Hub の登録情報)を設定から作る。まとめる道具は使わず、ファイルを写すだけ。
import { cp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { PROVIDERS } from "../common/stt.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const DEFAULTS = { serverUrl: "http://127.0.0.1:8000", sttProvider: "soniox", languages: ["ja"], evenPackageId: "com.example.sidekick" };

export async function readConfig(path = join(HERE, "../config.json")) {
  const text = await readFile(path, "utf8").catch(() => "{}");
  return { ...DEFAULTS, ...JSON.parse(text) };
}

/** 登録情報。通信先は、設定のサーバーと STT 事業者から作る(DS-09)。 */
export function manifest(config, { version, sdkVersion }) {
  const id = config.evenPackageId;
  if (!/^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+$/.test(id)) throw new Error(`evenPackageId に使えない値: ${id}(例: com.example.sidekick。小文字と数字だけ)`);
  const stt = PROVIDERS[config.sttProvider];
  if (!stt) throw new Error(`未対応の STT 事業者: ${config.sttProvider}`);
  const sttUrl = new URL(stt.url);
  return {
    package_id: id,
    edition: "202601",
    name: "Sidekick",
    version,
    min_sdk_version: sdkVersion,
    entrypoint: "even/index.html",
    permissions: [
      {
        name: "network",
        desc: "Sends the transcript to your own Sidekick server, and audio to the speech-to-text provider.",
        // WebSocket の書き方は公式文書にないので、https と wss の両方を入れる
        whitelist: [new URL(config.serverUrl).origin, `https://${sttUrl.host}`, `wss://${sttUrl.host}`],
      },
      { name: "g2-microphone", desc: "Listens to the conversation to look up helpful information." },
    ],
    supported_languages: ["ja"],
  };
}

export async function build({ config, out = join(HERE, "dist") }) {
  const sdk = dirname(createRequire(import.meta.url).resolve("@evenrealities/even_hub_sdk"));
  const sdkVersion = JSON.parse(await readFile(join(sdk, "../package.json"), "utf8")).version;
  const { version } = JSON.parse(await readFile(join(HERE, "package.json"), "utf8"));
  const app = join(out, "app");
  const info = manifest(config, { version, sdkVersion });
  await rm(app, { recursive: true, force: true });
  await mkdir(join(app, "even"), { recursive: true });
  await cp(join(HERE, "../common"), join(app, "common"), { recursive: true });
  for (const f of ["index.html", "main.js", "app.js", "events.js", "history.js", "history-view.js"]) await cp(join(HERE, f), join(app, "even", f));
  await cp(join(sdk, "index.js"), join(app, "even/sdk.js"));
  const { serverUrl, sttProvider, languages } = config;
  await writeFile(join(app, "even/config.js"), `export const config = ${JSON.stringify({ serverUrl, sttProvider, languages })};\n`);
  await writeFile(join(out, "app.json"), `${JSON.stringify(info, null, 2)}\n`);
  return { app, manifest: info };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const config = await readConfig();
  const { manifest: m } = await build({ config });
  console.log(`dist/ に作りました。通信先: ${m.permissions[0].whitelist.join(" ")}`);
  if (!config.serverUrl.startsWith("https://")) console.log("注意: 実機に入れるときは、serverUrl を https の URL にする");
}
