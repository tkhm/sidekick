// 表示内容の組み立て: サーバーの状態から、出すカードと状態の行を決める(ADR-G03)。画面に依存しない。
// 行への割り付けは layout.js。

const ERRORS = {
  unauthorized: "トークンが違います",
  "not found": "サーバーにグラス用の入口がありません",
  network: "サーバーに届きません",
  stt_key_limit: "音声認識の接続回数が上限です",
  stt_not_configured: "音声認識のキーが未設定です",
  stt_auth: "音声認識のキーが無効です",
  soniox_402: "音声認識の残高か予算が切れています",
};

export const errorText = (code) => ERRORS[code] ?? `音声認識エラー (${code})`;

/**
 * status : 1行の状態。エラーや切断、調べている語、話題の順に、あるものを出す
 * cards  : 新しい順のカード。tentative は「仮」
 */
export function buildDisplay(view, { linkLost = false, error = "" } = {}) {
  const cards = (view?.cards ?? []).map((c) => ({ title: c.title, body: c.summary, tentative: c.confidence === "low" }));
  const notice = error || (linkLost ? "接続が切れました" : view?.error ?? "");
  const checking = view?.status === "processing" && view.checking.length ? `調べ中: ${view.checking.join("、")}` : "";
  const topic = !cards.length && view?.topic ? `話題: ${view.topic}` : ""; // 語だけだと、調べている途中に見える
  return { cards, notice, status: notice || checking || topic };
}
