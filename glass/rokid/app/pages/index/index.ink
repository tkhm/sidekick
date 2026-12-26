<script def>
{ "navigationBarTitleText": "Sidekick" }
</script>

<script setup>
import { errorText } from "../../common/display.js";
import { openFetchEvents } from "../../common/events.js";
import { SCREENS } from "../../common/layout.js";
import { pair } from "../../common/pair.js";
import { createSidekick } from "../../common/sidekick.js";
import config from "../../config.js";
import { createControls } from "../../lib/controls.js";
import { openMic } from "../../lib/mic.js";
import { register } from "../../lib/register.js";

const TOKEN_KEY = "glassToken";
// AIUI の fetch は、指定しないと5秒で打ち切られ、受信し続ける状態の配信が切れる。切れたかどうかは、共通部品が合図の有無で見る
const openEvents = (url, options) => openFetchEvents(url, { ...options, init: { timeout: 24 * 60 * 60 * 1000 } });

export default {
  data: { body: [], status: "起動中", code: "", joinUrl: `${config.serverUrl.replace(/^https?:\/\/|\/+$/g, "")}/glass/join`, pairing: false, guide: false },

  onLoad(query) {
    // 開くときの引数でもトークンを渡せる(コードでの登録がないサーバー用)。config.token があるのはシミュレーター用だけ
    if (query?.token) localStorage.setItem(TOKEN_KEY, query.token);
    const token = config.token || localStorage.getItem(TOKEN_KEY);
    token ? this.connect(token) : this.register();
  },

  // コードを画面に出し、登録ページで入力されるのを待つ。画面が隠れても待ち続ける(スマホで入力している間に消えうる)
  async register() {
    if (this.pairing) return;
    this.disconnect();
    const abort = this.pairing = new AbortController();
    this.setData({ pairing: true, guide: false, body: [] });
    const token = await register({ pair, errorText, serverUrl: config.serverUrl, signal: abort.signal, onShow: (view) => this.setData(view) });
    if (abort.signal.aborted) return;
    this.pairing = null;
    if (!token) return; // 理由は、状態の行に出ている
    localStorage.setItem(TOKEN_KEY, token);
    this.setData({ pairing: false, code: "" });
    this.connect(token);
  },

  connect(token) {
    this.frame = { lines: [], notice: "" };
    this.micError = "";
    this.want = true; // 聞き取りを続けるか。タップで切り替える
    const session = this.session = {}; // つなぎ直したあとに、前の接続から届いたものを捨てる
    const live = (f) => (...args) => { if (this.session === session) f(...args); };

    this.controls = createControls({
      onToggle: () => { this.want = !this.want; this.want ? this.listen() : this.halt(); },
      onNew: () => this.app.newConversation().catch(() => { this.micError = "新しい会話にできませんでした"; this.draw(); }),
      onChange: live(() => this.draw()),
    });
    this.app = createSidekick({
      config,
      token,
      screen: SCREENS.rokid,
      platform: { openEvents },
      onFrame: live((f) => { this.frame = f; this.draw(); }),
      // 端末の登録が消された。シミュレーター用の決まったトークンなら、登録では直らないので、エラーを出したままにする
      onUnauthorized: live(() => { if (!config.token) this.register(); }),
      onListening: live((state) => {
        this.listening = state === "listening";
        this.draw();
        // 直らないエラー(残高切れなど)で共通部品が止まったら、マイクも止める
        if (state === "stopped" && this.mic) { this.want = false; this.halt(); }
      }),
    });
    if (this.visible) this.begin();
  },

  disconnect() {
    if (!this.app) return;
    this.session = null;
    this.halt();
    this.app.close();
    this.app = this.controls = null;
  },

  begin() {
    this.controls.shown();
    if (this.want) this.listen();
  },

  onShow() {
    this.visible = true;
    if (!this.app) return;
    if (this.hidden) this.app.resume();
    this.hidden = false;
    this.begin();
  },

  // 見えない間は聞かない。戻ったら、止める前の状態に戻す
  onHide() {
    this.visible = false;
    if (!this.app) return;
    this.hidden = true;
    this.controls.reset();
    this.halt();
  },

  onUnload() {
    this.pairing?.abort();
    this.disconnect();
  },

  // Wi-Fi とスマホの回線が切り替わると、つながっていたものが切れる
  onNetworkStatus(event) {
    if (event.online && !this.hidden) this.app?.resume();
  },

  onKeyUp(event) {
    if (this.controls?.keyUp(event.code)) event.preventDefault();
  },

  async listen() {
    const run = this.run = {}; // 開いている間に止められたら、この回の結果を捨てる
    this.micError = "";
    this.draw();
    try {
      await this.stopped; // 止めている途中(残りの結果を待っている)なら、終わってから始める
      if (this.run !== run) return;
      const mic = await openMic((pcm) => this.app.sendAudio(pcm), (e) => this.micFailed(e));
      if (this.run !== run) return mic.close();
      this.mic = mic;
      console.log("マイクの集音:", mic.mode);
      this.app.start();
    } catch (e) {
      if (this.run === run) this.micFailed(e);
    }
  },

  halt() {
    this.run = null;
    const mic = this.mic;
    this.mic = null;
    mic?.close();
    this.stopped = this.app.stop();
    this.draw();
  },

  micFailed(e) {
    console.error("マイク:", e.name, e.message);
    this.want = false;
    this.halt();
    this.micError = e.name === "NotAllowedError" ? "マイクが許可されていません" : "マイクを開けません";
    this.draw();
  },

  draw() {
    if (!this.app) return;
    const { lines, notice } = this.frame;
    const usual = lines.find((l) => l.role === "status")?.text ?? "";
    const body = lines.filter((l) => l.role === "body").map((l) => l.text);
    this.setData({
      body,
      guide: !body.length,
      status: this.controls.confirming() ? "新しい会話にするならタップ" : this.micError || notice || (!this.want ? "停止中。タップで再開" : this.listening ? usual || "聞き取り中" : "接続中"),
    });
  },
};
</script>

<page>
  <view class="screen">
    <view ink:if="{{pairing}}" class="cards">
      <text ink:if="{{code}}" class="text">招待のリンクか {{joinUrl}} をスマホなどで開き、次のコードを入れる</text>
      <text ink:if="{{code}}" class="code">{{code}}</text>
      <text class="text">聞き取り中は、相手の声も含めて、音声が Soniox に、文字が Claude に送られる</text>
    </view>
    <view ink:elif="{{guide}}" class="cards">
      <text class="line dim">タップ：停止と再開</text>
      <text class="line dim">スワイプのあとタップ：新しい会話</text>
      <text class="line dim">音声は Soniox に、文字は Claude に送られる</text>
    </view>
    <view ink:else class="cards"><text ink:for="{{body}}" class="line">{{item}}</text></view>
    <text class="line status">{{status}}</text>
  </view>
</page>

<style>
/* 文字の大きさと行の高さは、common/layout.js の rokidScreen(18) と揃える。行分けは済んでいるので、折り返さない */
.screen { display: flex; flex-direction: column; justify-content: space-between; box-sizing: border-box; width: 100vw; height: 100vh; padding: 6px 10px; background: #000; }
.cards { display: flex; flex-direction: column; }
.line { color: #40ff5e; font-size: 18px; line-height: 25px; height: 25px; white-space: nowrap; }
.status, .dim { opacity: 0.6; }
.text { color: #40ff5e; font-size: 18px; line-height: 25px; }
.code { color: #40ff5e; font-size: 48px; line-height: 80px; }
</style>
