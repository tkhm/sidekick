// 登録ページ。招待は URL の # のあとに付いて届く(# のあとは、サーバーに送られない)。
const $ = (id) => document.getElementById(id);
const ERRORS = {
  bad_key: "招待が無効か、期限が切れている。サービス提供者に、新しい招待を頼む。",
  bad_code: "コードが違うか、期限が切れている。グラスに出ているコードを確かめる。5回まちがえると、招待が使えなくなる。",
  too_many_requests: "回数が多すぎる。1分ほど待って、やり直す。",
};

const invite = location.hash.slice(1);
if (invite) {
  $("key").value = invite;
  $("keyRow").hidden = true;
}

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("send").disabled = true;
  $("message").textContent = "登録中";
  try {
    const r = await fetch("/glass/join", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: $("key").value.trim(), code: $("code").value }) });
    const data = await r.json().catch(() => ({}));
    if (r.ok) {
      $("form").hidden = true;
      history.replaceState(null, "", location.pathname);
      $("message").textContent = "登録できた。数秒でグラスの表示が変わり、使えるようになる。";
      return;
    }
    $("message").textContent = ERRORS[data.error] ?? "登録できない。時間をおいて、やり直す。";
  } catch {
    $("message").textContent = "サーバーに届かない。通信を確かめて、やり直す。";
  }
  $("send").disabled = false;
});
