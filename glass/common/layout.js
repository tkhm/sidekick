// 画面への割り付け: カードを、機種の寸法に合わせて行に分ける。会話中にめくらせないので、すべて1画面に収める。
// 行分けまでここで済ませ、機種別の接続部分は、受け取った行をそのまま描く。

// 半角の文字の幅(px)。Even G2 の内蔵フォントの値(公式の計測ライブラリ @evenrealities/pretext 0.1.4)。空白(U+0020)から ~ まで
const EVEN_ASCII = [5, 4, 6, 15, 13, 14, 16, 4, 7, 7, 8, 10, 5, 10, 5, 8, 12, 8, 12, 12, 13, 12, 12, 13, 12, 12, 4, 5, 10, 10, 10, 12, 17, 14, 12, 12, 12, 11, 11, 12, 12, 6, 9, 12, 10,
  16, 12, 12, 12, 12, 12, 12, 12, 12, 14, 16, 14, 14, 13, 7, 8, 7, 10, 9, 4, 12, 11, 11, 11, 11, 10, 11, 11, 4, 7, 10, 4, 16, 11, 11, 11, 11, 8, 11, 8, 12, 12, 16, 12, 12, 10, 9, 4, 9, 16];

const ascii = (c) => c >= " " && c <= "~";

/** Rokid の画面(480×352 から、余白を引いた分)。文字の大きさは CSS で変えられる。公式の本文は 15px。半角の幅は見積もり。 */
export function rokidScreen(fontPx) {
  const linePx = Math.round(fontPx * 1.4);
  return { width: 460, rows: Math.floor(340 / linePx), fontPx, linePx, charPx: (c) => (ascii(c) ? fontPx * 0.6 : fontPx) };
}

/** 機種ごとの画面。width は文字を置ける幅、rows は行数。最後の1行は状態の行に使う。 */
export const SCREENS = {
  // 文字の大きさ(全角20px)と行の高さ(27px)は、ファームウェアで固定されている
  even: { width: 560, rows: 10, fontPx: 20, linePx: 27, charPx: (c) => (ascii(c) ? EVEN_ASCII[c.charCodeAt(0) - 32] : 20) },
  rokid: rokidScreen(18),
};

const NO_LINE_START = /^[、。，．・：；？！?!,.:;)\]}」』】〕）〉》%％ーぁぃぅぇぉっゃゅょァィゥェォッャュョ々〜～…]/;
const NO_LINE_END = /[「『【〔（(〈《[]$/;

export const textPx = (text, screen) => [...text].reduce((sum, c) => sum + screen.charPx(c), 0);

/** 行に分ける。英数字のまとまり(3,500 など)は途中で切らず、句読点や閉じかっこを行の頭に置かない。 */
export function wrap(text, screen) {
  // G2 のフォントには半角カナがないので、全角にする
  const clean = text.replace(/[\uff61-\uff9f]+/g, (s) => s.normalize("NFKC")).replace(/\s+/g, " ").trim();
  const units = clean.match(/[A-Za-z0-9.,:/%+\-_@&'$#]+|[^]/gu) ?? [];
  const lines = [];
  let line = [];
  const width = (us) => us.reduce((sum, u) => sum + textPx(u, screen), 0);
  const flush = () => { lines.push(line.join("").trimEnd()); line = []; };
  for (const u of units.flatMap((x) => (textPx(x, screen) > screen.width ? [...x] : [x]))) {
    if (line.length && u !== " " && width(line) + textPx(u, screen) > screen.width) {
      // 行の頭・終わりに置けない文字があれば、前の文字ごと次の行に送る(送るのは3つまで)
      const carry = [];
      while (line.length > 1 && carry.length < 3 && (NO_LINE_START.test(carry[0] ?? u) || NO_LINE_END.test(line.at(-1)))) carry.unshift(line.pop());
      flush();
      line = carry;
    }
    if (line.length || u !== " ") line.push(u);
  }
  if (line.length) flush();
  return lines;
}

const MAX_CARDS = 3;

/**
 * カード1件を「・見出し：本文」と続けて書き、2行目からは1字下げる。
 * rows 行に入りきらないときは、入るところまでの文で終える(文の途中では切らない)。
 */
function cardLines(card, screen, rows) {
  const title = `${card.title}${card.tentative ? "(仮)" : ""}`;
  const sentences = card.body.match(/[^。]+。?/g) ?? [];
  const inner = { ...screen, width: screen.width - screen.charPx("・") };
  const lay = () => wrap(sentences.length ? `${title}：${sentences.join("")}` : title, inner);
  let lines = lay();
  while (lines.length > rows && sentences.length > 1) {
    sentences.pop();
    lines = lay();
  }
  return lines.slice(0, rows).map((text, i) => ({ role: "body", text: `${i ? "　" : "・"}${text}` }));
}

/**
 * カードを新しい順に3件まで、1画面に並べる。行は { role: "body", text }。
 * 全文が入らない古いカードは出さない。いちばん新しい1件だけは、短くしてでも出す。
 */
export function layoutCards(cards, screen) {
  const rows = screen.rows - 1;
  const shown = [];
  for (const card of cards.slice(0, MAX_CARDS)) {
    const lines = cardLines(card, screen, shown.length ? Infinity : rows);
    if (shown.length + lines.length > rows) break;
    shown.push(...lines);
  }
  return shown;
}

/** 状態の行(1行に入らない分は省く)。カードの文は、ここには出さない。 */
export function statusLine(text, screen) {
  const lines = wrap(text, screen);
  return lines.length > 1 ? `${wrap(text, { ...screen, width: screen.width - screen.charPx("…") })[0]}…` : lines[0] ?? "";
}
