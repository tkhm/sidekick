// 端末の登録: 共通部品の pair(../common/pair.js)を、つながるまで続ける。
const RETRY_MS = 10000;
const CODES = { network: 1, pair_busy: 1, too_many_requests: 1 };

/**
 * 登録が済んだら、保存するトークンを返す。中断されたときと、サーバーがコードでの登録に対応していないときは null。
 * onShow({ code, status }) は、画面に出すものが変わるたびに呼ぶ。
 */
export async function register({ pair, errorText, serverUrl, signal, onShow, wait = (ms) => new Promise((ok) => setTimeout(ok, ms)) }) {
  onShow({ code: "", status: "接続中" });
  for (;;) {
    try {
      return await pair({ serverUrl, signal, onCode: (code) => onShow({ code, status: "登録を待っています" }) });
    } catch (e) {
      if (signal.aborted) return null;
      if (e.status === 401 || e.status === 404) { // ローカル版のサーバーには、登録の入口がない
        onShow({ code: "", status: "このサーバーではコードで登録できません" });
        return null;
      }
      onShow({ code: "", status: CODES[e.code] ? errorText(e.code) : "サーバーのエラーです" });
      await wait(RETRY_MS);
      if (signal.aborted) return null;
    }
  }
}
