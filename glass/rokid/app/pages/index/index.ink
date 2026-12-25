<script def>
{ "navigationBarTitleText": "Sidekick" }
</script>

<script setup>
import { openFetchEvents } from "../../common/events.js";
import { SCREENS } from "../../common/layout.js";
import { createSidekick } from "../../common/sidekick.js";
import config from "../../config.js";
import { createControls } from "../../lib/controls.js";
import { openMic } from "../../lib/mic.js";

const TOKEN_KEY = "glassToken";
// AIUI の fetch は、指定しないと5秒で打ち切られ、受信し続ける状態の配信が切れる。切れたかどうかは、共通部品が合図の有無で見る
const openEvents = (url, options) => openFetchEvents(url, { ...options, init: { timeout: 24 * 60 * 60 * 1000 } });

export default {
  data: { body: [], status: "起動中" },

  onLoad(query) {
    // トークンは、開くときの引数で一度だけ渡し、グラスに保存する。config.token があるのはシミュレーター用だけ
    if (query?.token) localStorage.setItem(TOKEN_KEY, query.token);
    const token = config.token || localStorage.getItem(TOKEN_KEY);
    this.frame = { lines: [], notice: "" };
    this.micError = "";
    this.want = Boolean(token); // 聞き取りを続けるか。タップで切り替える
    if (!token) return this.setData({ status: "トークンが未設定です" });

    this.controls = createControls({
      onToggle: () => { this.want = !this.want; this.want ? this.listen() : this.halt(); },
      onNew: () => this.app.newConversation().catch(() => { this.micError = "新しい会話にできませんでした"; this.draw(); }),
      onChange: () => this.draw(),
    });
    this.app = createSidekick({
      config,
      token,
      screen: SCREENS.rokid,
      platform: { openEvents },
      onFrame: (f) => { this.frame = f; this.draw(); },
      onListening: (state) => {
        this.listening = state === "listening";
        this.draw();
        // 直らないエラー(残高切れなど)で共通部品が止まったら、マイクも止める
        if (state === "stopped" && this.mic) { this.want = false; this.halt(); }
      },
    });
  },

  onShow() {
    if (!this.app) return;
    this.controls.shown();
    if (this.hidden) this.app.resume();
    this.hidden = false;
    if (this.want) this.listen();
  },

  // 見えない間は聞かない。戻ったら、止める前の状態に戻す
  onHide() {
    if (!this.app) return;
    this.hidden = true;
    this.controls.reset();
    this.halt();
  },

  onUnload() {
    if (!this.app) return;
    this.want = false;
    this.halt();
    this.app.close();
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
    const { lines, notice } = this.frame;
    const usual = lines.find((l) => l.role === "status")?.text ?? "";
    this.setData({
      body: lines.filter((l) => l.role === "body").map((l) => l.text),
      status: this.controls.confirming() ? "新しい会話にするならタップ" : this.micError || notice || (this.want ? usual || (this.listening ? "聞き取り中" : "接続中") : "停止中。タップで再開"),
    });
  },
};
</script>

<page>
  <view class="screen">
    <view class="cards"><text ink:for="{{body}}" class="line">{{item}}</text></view>
    <text class="line status">{{status}}</text>
  </view>
</page>

<style>
/* 文字の大きさと行の高さは、common/layout.js の rokidScreen(18) と揃える。行分けは済んでいるので、折り返さない */
.screen { display: flex; flex-direction: column; justify-content: space-between; box-sizing: border-box; width: 100vw; height: 100vh; padding: 6px 10px; background: #000; }
.cards { display: flex; flex-direction: column; }
.line { color: #40ff5e; font-size: 18px; line-height: 25px; height: 25px; white-space: nowrap; }
.status { opacity: 0.6; }
</style>
