// 記録したカードを、スマホの画面に並べる。
// 外のブラウザを開く方法は、公式にはまだない。リンクが効かない機種のために、URL のコピーも付ける。
const time = new Intl.DateTimeFormat("ja", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });

function el(tag, props, ...children) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...children);
  return e;
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch { // 使えない WebView では、選択してコピーする
    const box = el("textarea", { value: text, readOnly: true });
    document.body.append(box);
    box.select();
    const ok = document.execCommand("copy");
    box.remove();
    return ok;
  }
}

function source(url) {
  let host;
  try { host = new URL(url).hostname.replace(/^www\./, ""); } catch { return []; }
  const button = el("button", { type: "button", textContent: "URL をコピー" });
  // 別の画面で開く。この画面が出典のページに替わると、聞き取りが止まる
  const link = el("a", { href: url, target: "_blank", rel: "noopener noreferrer", textContent: host });
  const line = el("p", { className: "source" }, "出典: ", link, " ", button);
  button.addEventListener("click", async () => {
    if (await copy(url).catch(() => false)) button.textContent = "コピーしました";
    else line.replaceChildren(`出典: ${url}`); // 長押しで選べるように、全体を出す
  });
  return [line];
}

export function renderHistory(root, talks) {
  root.replaceChildren(...talks.map((t) => el("section", {},
    el("h3", { textContent: `${time.format(t.at)} からの会話` }),
    ...t.cards.map((c) => el("article", {},
      el("h4", { textContent: c.low ? `${c.title}(仮)` : c.title }),
      el("p", { textContent: c.summary }),
      ...source(c.url))))));
}
