// 音声入力 (Web Speech API)。認識結果を onText に渡すだけ。
// Chrome は Google、Safari は Apple の認識サービスに音声が送られる。Firefox は非対応。
// 話者は区別できないので、呼び出し側は "unknown" として扱う。
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;

// 暫定の文字(話している途中の文字)の送り方。Chrome は、話が途切れるまで「確定」を出さず、盛り上がると数十秒かかる。
// そこで、話している途中でも暫定の文字を送るが、秒数ではなく「文字がどれだけ増えたか」で決める
// (2.5秒ごとに送ると、解析と検索が増えすぎた)。サーバー側でも、解析を起こすのは一定の文字数がたまったときだけ。
const PROVISIONAL_FIRST_CHARS = 20; // 最初の暫定を送る長さ
const PROVISIONAL_GROWTH_CHARS = 20; // 前回送ってから、これだけ増えたら送る
const PROVISIONAL_MIN_GAP_MS = 3000; // 連続して送りすぎないための下限

export function setupVoice({ button, onText, onInterim, onError, onState, labels }) {
  const L = { on: "● 録音中", off: "🎤 開始", ...labels };
  let rec = null;
  let want = false;
  let heardStart = null; // 最初の途中結果が出た時刻(確定までの長さの計測用)
  let session = 0; // 認識を始め直すたびに増やす(発話の ID に使う)
  let lastSound = 0; // 音(話し声)を検出した最後の時刻
  let lastResult = 0; // 認識結果を受け取った最後の時刻
  let quickEnds = 0; // すぐ終わってしまう回数の連続(再開の間隔を延ばす)
  let startedAt = 0;
  const sent = new Map(); // 発話ごとに、最後に暫定で送った文字と時刻

  const setState = (on) => {
    want = on;
    button.textContent = on ? L.on : L.off;
    button.classList.toggle("rec", on);
    onState?.(on);
    if (!on) onInterim?.("");
  };

  function start() {
    try { rec?.abort(); } catch { /* 既に終わっている */ }
    rec = new SR();
    startedAt = performance.now();
    session += 1;
    rec.lang = "ja-JP";
    rec.continuous = true;
    rec.interimResults = true;
    rec.onsoundstart = () => { lastSound = performance.now(); };
    rec.onresult = (e) => {
      lastResult = performance.now();
      quickEnds = 0;
      let pending = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        const text = r[0].transcript.trim();
        const uid = `${session}-${i}`;
        if (r.isFinal) {
          const ms = heardStart == null ? null : Math.round(performance.now() - heardStart);
          heardStart = null;
          sent.delete(uid);
          if (text) onText(text, ms, { uid, provisional: false });
        } else {
          pending += text;
          if (pending && heardStart == null) heardStart = performance.now();
          // 話している途中の暫定の文字: 前回送ってから一定時間たち、文字が変わっていれば送る
          const prev = sent.get(uid);
          const now = performance.now();
          const grown = text.length - (prev?.text.length ?? 0);
          if (text !== prev?.text && grown >= (prev ? PROVISIONAL_GROWTH_CHARS : PROVISIONAL_FIRST_CHARS) && (!prev || now - prev.at >= PROVISIONAL_MIN_GAP_MS)) {
            sent.set(uid, { text, at: now });
            onText(text, null, { uid, provisional: true });
          }
        }
      }
      onInterim?.(pending);
    };
    rec.onerror = (e) => {
      if (e.error === "no-speech" || e.error === "aborted") return; // 無音での終了は普通に起きる
      const msg = {
        "not-allowed": "マイクが許可されていません (HTTPS または localhost で開き、許可してください)",
        "service-not-allowed": "このブラウザでは音声認識サービスが使えません",
        "network": "音声認識サービスに接続できません (このブラウザでは使えない可能性があります)",
        "audio-capture": "マイクが見つかりません",
      }[e.error] ?? `音声認識エラー: ${e.error}`;
      setState(false);
      onError?.(msg);
    };
    // 一定時間の無音などでブラウザ側が止めるので、聞き続ける間は再開する
    // すぐ終わる(1秒未満)状態が続くときは、間隔を延ばす(最大5秒)。
    const mine = rec;
    rec.onend = () => {
      if (!want || mine !== rec) return;
      quickEnds = performance.now() - startedAt < 1000 ? quickEnds + 1 : 0;
      setTimeout(() => want && mine === rec && start(), Math.min(300 * 2 ** quickEnds, 5000));
    };
    rec.start();
  }

  // 見張り: 音は聞こえたのに、9秒たっても結果が出ない(iPhone で、認識が黙ることがある)ときは、作り直して始め直す。
  // 無音のときは何もしない(認識が結果を出さないのは、普通)。
  setInterval(() => {
    if (want && lastSound > lastResult && performance.now() - lastSound > 9000) { lastResult = lastSound = performance.now(); start(); }
  }, 3000);

  if (!SR) {
    button.disabled = true;
    button.title = "このブラウザは音声認識に対応していません (Chrome か Safari を使ってください)";
    return;
  }
  // 画面の復帰(ロック解除など)で、聞く状態のはずなのに止まっていれば、始め直す
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && want) start(); });
  button.addEventListener("click", () => {
    if (want) { setState(false); rec?.stop(); return; }
    onError?.("");
    setState(true);
    start();
  });
}
