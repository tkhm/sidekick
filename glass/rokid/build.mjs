// AIUI のアプリを組み立てる。AIUI はアプリのフォルダーの外を読めないので、共通部品と設定を写してまとめる。
//   node build.mjs         out/app  グラスに入れる版。トークンは含めない
//   node build.mjs --sim   out/sim  シミュレーター用。リポジトリの .env の GLASS_TOKEN を埋め込む(グラスや AIUI Studio に入れない)
//   node build.mjs --sim --pair   埋め込まず、グラスと同じようにコードで登録する
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const at = (path) => fileURLToPath(new URL(path, import.meta.url));
const sim = process.argv.includes("--sim");
const out = at(sim ? "out/sim/" : "out/app/");

const config = JSON.parse(readFileSync(at(existsSync(at("../config.json")) ? "../config.json" : "../config.example.json"), "utf8"));
const pairing = process.argv.includes("--pair");
if (sim && pairing) config.serverUrl = config.serverUrl.replace(/:8000\/?$/, ":8788"); // 登録があるのは Worker 版だけ(worker/local.py)
if (sim && !pairing) {
  const env = existsSync(at("../../.env")) ? readFileSync(at("../../.env"), "utf8") : "";
  config.token = process.env.GLASS_TOKEN || env.match(/^GLASS_TOKEN=["']?([^"'\s#]+)/m)?.[1];
  if (!config.token) throw new Error(".env に GLASS_TOKEN がない");
} else {
  delete config.token;
  if (!sim && !config.serverUrl.startsWith("https://")) console.warn(`注意: ${config.serverUrl} にはグラスから届かない。glass/config.json の serverUrl を https の URL にする`);
}

mkdirSync(out, { recursive: true });
// .aix/ には、インストールで使うアプリの ID が入る。消すと別のアプリとして入り、保存したトークンも引き継がれない
for (const name of readdirSync(out)) if (name !== ".aix") rmSync(out + name, { recursive: true });
cpSync(at("app/"), out, { recursive: true });
cpSync(at("../common/"), `${out}common/`, { recursive: true });
writeFileSync(`${out}config.js`, `export default ${JSON.stringify(config, null, 2)};\n`);
console.log(out);
