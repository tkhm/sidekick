// デモの画面。そのまま開けば実時間で再生し、?film を付けると film.mjs が1コマずつ進める。
//   ?run=script.json  再生する台本か記録   ?device=even | rokid
import { drawLens } from "../check/lens.js";
import { SCREENS } from "../common/layout.js";
import { createPlayer } from "./player.js";

const SOURCE = {
  script: "見本の映像。会話も応答も台本。調べる時間は、Web 版の実測の平均(約4.5秒)に合わせた",
  server: "グラスの応答と待ち時間は、サーバーの動作を記録したもの。会話は台本の文字で、音声認識は通していない",
};
const DEVICE = { even: "Even G2", rokid: "Rokid" };

const $ = (id) => document.getElementById(id);
const query = new URLSearchParams(location.search);
const device = query.get("device") ?? "even";
const run = await fetch(query.get("run") ?? "script.json").then((r) => r.json());
const player = createPlayer(run, { device });

$("lens").classList.add(device);
$("device").textContent = DEVICE[device];
$("source").textContent = SOURCE[run.source];

/** 時刻 t の画面を描き、続きがあるかを返す。 */
function show(t) {
  const s = player.step(t);
  if (s.frame) drawLens($("lens"), device, SCREENS[device], s.frame.lines);
  $("talk").replaceChildren(...s.lines.map((l) => {
    const p = document.createElement("p");
    p.className = `${l.speaker}${l.done ? "" : " hearing"}`;
    p.textContent = l.text;
    return p;
  }));
  for (const id of ["hearing", "researching", "shown"]) $(id).classList.toggle("on", s[id]);
  $("researching").lastElementChild.textContent = !s.researching ? "" : s.query ? `検索中: ${s.query}` : "調べるか判断中";
  $("shown").lastElementChild.textContent = s.took == null ? "" : `調べ始めから${s.took.toFixed(1)}秒`;
  $("clock").textContent = `${Math.floor(t)}秒`;
  return !player.done;
}

if (query.has("film")) {
  let last = "";
  window.film = (t) => { // 前のコマから変わったかも返す。変わらなければ、撮り直さずに済む
    const more = show(t), now = document.querySelector("main").innerHTML, changed = now !== last;
    last = now;
    return { more, changed };
  };
} else {
  const began = performance.now();
  const loop = () => { if (show((performance.now() - began) / 1000)) requestAnimationFrame(loop); };
  loop();
}
