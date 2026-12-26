// 登録のデモの画面。signup.mjs から渡された状態を、そのまま描く。
import { drawLens } from "../check/lens.js";
import { SCREENS } from "../common/layout.js";

const $ = (id) => document.getElementById(id);

/** 左に実際の画面(screen。まだ開いていなければ空)、右にグラスの表示(lens)と説明を出す。 */
window.draw = async ({ chapter, who, url, screen, touch, caption, lens, source, sec }) => {
  [...$("chapters").children].forEach((li, i) => li.classList.toggle("on", i === chapter));
  $("who").textContent = who;
  $("glassNote").textContent = `グラスの画面(${lens.length ? "Even G2 の寸法で再現" : "まだアプリを開いていない"})`;
  $("source").textContent = source;
  $("clock").textContent = `${sec}秒`;
  drawLens($("lens"), "even", SCREENS.even, lens);
  $("caption").textContent = caption;
  $("url").textContent = url;
  $("touch").hidden = !touch;
  if (touch) Object.assign($("touch").style, { left: `${touch.x}px`, top: `${touch.y}px` });
  $("screen").hidden = !screen;
  if (screen && $("screen").src !== screen) {
    $("screen").src = screen;
    await $("screen").decode();
  }
};
