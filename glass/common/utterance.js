// STT から届く文字を、発話(暫定・確定)にまとめる。事業者にも画面にも依存しない。

// 暫定の文字を送る条件。Web 版(static/voice.js)と同じ値にする。
const PROVISIONAL_FIRST_CHARS = 20;
const PROVISIONAL_GROWTH_CHARS = 20;
const PROVISIONAL_MIN_GAP_MS = 3000;
// 区切りが来ないまま、確定した文字がこれを超えたら、そこで1つの発話とする(サーバーは後ろ500字しか使わない)
const MAX_UTTERANCE_CHARS = 300;

export class UtteranceBuilder {
  /** onUtterance(text, { uid, provisional, heardMs }) / onInterim(text): いま話している途中の文字 */
  constructor({ onUtterance, onInterim, now = Date.now, idPrefix = `g${Math.random().toString(36).slice(2, 10)}` }) {
    Object.assign(this, { onUtterance, onInterim, now, idPrefix });
    this.count = 0; // 発話の ID は「起動ごとの乱数 + 連番」。Web 版と同じ会話に入っても、ぶつからない
    this._clear();
  }

  _clear() {
    this.count += 1;
    this.final = "";
    this.interim = "";
    this.startedAt = null;
    this.sent = null; // 最後に暫定で送った { text, at }
  }

  /** finalText: 新しく確定した分(足していく)。interimText: まだ変わりうる分(毎回、置き換える)。 */
  update(finalText, interimText) {
    this.final += finalText;
    this.interim = interimText;
    const text = (this.final + this.interim).trim();
    if (text && this.startedAt == null) this.startedAt = this.now();
    if (this.final.length >= MAX_UTTERANCE_CHARS) {
      const rest = this.interim;
      this.interim = "";
      this.end();
      if (rest) this.update("", rest);
      return;
    }
    this.onInterim?.(text);
    const grown = text.length - (this.sent?.text.length ?? 0);
    if (grown < (this.sent ? PROVISIONAL_GROWTH_CHARS : PROVISIONAL_FIRST_CHARS)) return;
    if (this.sent && this.now() - this.sent.at < PROVISIONAL_MIN_GAP_MS) return;
    this.sent = { text, at: this.now() };
    this.onUtterance(text, { uid: this._uid(), provisional: true, heardMs: null });
  }

  /** 発話の区切り。まだ確定していない分も、そのまま確定として送る(接続が切れたときに、聞いた分を失わないため)。 */
  end() {
    const text = (this.final + this.interim).trim();
    const uid = this._uid(), heardMs = this.startedAt == null ? null : this.now() - this.startedAt;
    this._clear();
    this.onInterim?.("");
    if (text) this.onUtterance(text, { uid, provisional: false, heardMs });
  }

  _uid() { return `${this.idPrefix}-${this.count}`; }
}
