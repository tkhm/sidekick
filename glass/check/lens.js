// グラスの画面を SVG で描く。確認画面とデモ動画の両方で使う。
import { textPx } from "../common/layout.js";

const SIZE = { even: [576, 288], rokid: [448, 352] };

export function drawLens(svg, name, screen, lines) {
  const [w, h] = SIZE[name], left = (w - screen.width) / 2;
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("width", w);
  svg.replaceChildren(...lines.filter((l) => l.text).map((l) => {
    const t = document.createElementNS("http://www.w3.org/2000/svg", "text");
    const row = l.role === "status" ? screen.rows - 1 : lines.indexOf(l); // 状態は、いつも一番下の行
    const top = (h - screen.rows * screen.linePx) / 2 + row * screen.linePx;
    // ブラウザの書体でも、行の幅は機種の値に合わせる
    for (const [k, v] of Object.entries({ x: left, y: top + screen.linePx * 0.78, class: l.role, "font-size": screen.fontPx, textLength: textPx(l.text, screen) })) t.setAttribute(k, v);
    t.setAttribute("xml:space", "preserve"); // 字下げの空白を残す
    t.textContent = l.text;
    return t;
  }));
}
