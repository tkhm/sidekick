// 利用者の管理画面。招待、上限、停止、端末の削除と、今月の使用量。
const $ = (id) => document.getElementById(id);
const usd = (x) => `${x.toFixed(2)}ドル`;

function el(tag, props = {}, ...children) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...children);
  return e;
}

async function call(op, body = {}) {
  const r = await fetch(`/admin/api/${op}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`できなかった (${r.status})`);
  return r.json();
}

/** 操作をして、一覧を読み直す。 */
async function act(fn) {
  $("message").textContent = "";
  try {
    await fn();
    await load();
  } catch (e) {
    $("message").textContent = e.message;
  }
}

function showInvite(name, invite) {
  $("link").hidden = false;
  $("linkFor").textContent = `${name} に送る招待リンク`;
  $("url").value = `${location.origin}/glass/join#${invite}`;
}

function userView(u) {
  const limit = el("input", { type: "number", min: 0.01, max: 1000, step: 0.01, value: u.limit_usd });
  const update = (stopped) => act(() => call("update_user", { user: u.id, limit_usd: Number(limit.value), stopped }));
  const button = (text, onclick) => el("button", { type: "button", textContent: text, onclick });
  const { searches, tokens_in, tokens_out, stt_sec } = u.usage;
  const devices = u.devices.map((d) => el("div", { className: "row" },
    el("span", { textContent: `端末 ${d.id}(${new Date(d.created * 1000).toLocaleDateString("ja-JP")} に登録)` }),
    button("この端末を外す", () => confirm(`${u.name} の端末 ${d.id} を外す`) && act(() => call("remove_device", { user: u.id, device: d.id })))));
  return el("section", {},
    el("h2", { textContent: u.name + (u.stopped ? "(停止中)" : "") }),
    el("p", { textContent: `今月 ${usd(u.usage.usd)} / ${usd(u.limit_usd)}` }),
    el("p", { className: "mut", textContent: `検索 ${searches}回、トークン 入力 ${tokens_in.toLocaleString()}・出力 ${tokens_out.toLocaleString()}、音声認識 ${Math.round(stt_sec / 60)}分` }),
    ...(devices.length ? devices : [el("p", { className: "mut", textContent: "登録済みの端末はない" })]),
    el("div", { className: "row" },
      el("label", {}, "月の上限(ドル)", limit),
      button("上限を変える", () => update(u.stopped)),
      button(u.stopped ? "再開する" : "止める", () => update(!u.stopped)),
      button("招待を作り直す", () => act(async () => showInvite(u.name, (await call("invite", { user: u.id })).invite))),
      button("消す", () => confirm(`${u.name} と、登録した端末を消す`) && act(() => call("remove_user", { user: u.id })))));
}

async function load() {
  const o = await call("overview");
  $("total").textContent = `${o.month} の全体: ${usd(o.used_usd)} / ${usd(o.total_usd)}`;
  $("bar").value = o.used_usd / o.total_usd;
  $("users").replaceChildren(...o.users.map(userView));
}

$("add").addEventListener("submit", (e) => {
  e.preventDefault();
  act(async () => {
    const name = $("name").value;
    showInvite(name, (await call("add_user", { name, limit_usd: Number($("limit").value) })).invite);
    $("name").value = "";
  });
});
$("copy").addEventListener("click", () => navigator.clipboard.writeText($("url").value));
act(async () => {});
