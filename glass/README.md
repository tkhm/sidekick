# グラス用アプリ

Sidekick を Even G2 と Rokid Glasses で使うための部品。2機種で共通の部品、それをブラウザで確かめる画面、機種別の接続部分からなる。

| 場所 | 中身 |
|---|---|
| `even/` | Even G2 のアプリ。動かし方、操作、実機で確かめることは `even/README.md` |
| `common/` | 共通部品(素の JS、依存なし)。入口は `sidekick.js` の `createSidekick` |
| `rokid/` | Rokid Glasses 用の AIUI アプリ。[動かし方と、実機で確かめること](rokid/README.md) |
| `demo/` | デモ動画の撮影。台本の会話を再生し、グラスの画面の変化を MP4 と GIF にする |
| `check/` | 確認画面。マイク、録音、文字のどれかを入れて、カードが出るまでを見る |
| `VERIFY.md` | 配備や実機の前に、手元で確かめること。手順と合格の目安 |
| `test/` | 共通部品のテスト。`npm test`(費用なし) |
| `../src/sidekick/glass_llm.py` | カードに何を出すかの基準とプロンプト |
| `../src/sidekick/glass.py` | サーバーの入口の共通部分。ローカル版は `glass_app.py`、Worker 版は `worker/src/entry.py` がつなぐ |

## 音声と文字の送り先

聞き取り中は、会話の相手や周りの人の声も送られる。使う人は、先に相手に伝える。登録ページは、同じことを示し、確認を求めてから登録する。

| 送り先 | 送るもの | 残るもの |
|---|---|---|
| Soniox(音声認識) | マイクの音声。アプリから直接届き、Sidekick のサーバーは通らない | リアルタイム認識では、音声も文字も保存しない([説明](https://docs.soniox.com/security-and-privacy))。使った時間などの記録は残る |
| Claude(Anthropic の API) | 文字にした会話。調べることを決め、Web で検索する | 原則30日以内に削除される。規約違反の疑いなどでは、より長く残ることがある([説明](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data)) |
| Sidekick のサーバー | 文字にした会話 | 会話とカードはメモリにだけ置き、保存しない。Worker 版が保存するのは、利用者の呼び名、登録した端末、月ごとの使用量だけ |

Even G2 のアプリは、グラスに出たカードと出典を、本人のスマホの中に7日間残す(`even/README.md` の「カードをあとで見る」)。Rokid には残らない。

## ブラウザで動かす

1. リポジトリの `.env` に足す。`GLASS_TOKEN` がなければ、グラス用の入口は開かない。
   ```
   GLASS_TOKEN=(24文字以上の乱数。openssl rand -hex 24 など)
   SONIOX_API_KEY=(Soniox のキー。文字で送るだけなら、なくてよい)
   ```
2. サーバーと確認画面を、別々に起動する。
   ```
   uv run sidekick
   python3 -m http.server 5173 -d glass --bind 127.0.0.1
   ```
3. `http://localhost:5173/check/` を開き、トークンを入れて接続する。

Even G2 と Rokid のどちらの画面で見るかは、画面の上で切り替える。`ANTHROPIC_API_KEY` がなければモックで動き、「スタール」を含む文にだけ、決まったカードを返す。サーバーの URL を変えるときは、`config.example.json` を `config.json` に写して書く(Git に入らない)。録音した会話は、リポジトリの管理外に置く。

ローカル版のトークンが守るのは、グラス用のパスだけ。Web 版のパスには認証がないので、ローカル版を外に公開しない。

## カードに何を出すか

グラスから来た発話には、Web 版とは別の基準(`../src/sidekick/glass_llm.py`)を使う。`GLASS_TOKEN` がないとき、Web 版の画面から来た発話のときは、Web 版の基準のまま。

| | Web 版 | グラス用 |
|---|---|---|
| 調べること | 名指しされたものの説明、聞かれたことの答え | 聞かれたことの答えと、会話の少し先にあること |
| 見出し | 短い名称 | 分かったことそのもの(目安15字) |
| 本文 | 60字以内 | 目安65字。文の途中では切らない |
| 1回の解析 | 検索2回、カード3枚まで | 検索1回、カード2〜3枚。観点と出典が同じカードは重ねない |
| 質問も迷いもない話題 | 名指しされたものだけ調べる | 具体的な話題なら調べる。検索は30秒以上空ける |

同じ会話を両方の基準に渡して、カードを見比べる(`ANTHROPIC_API_KEY` が要る。約0.2ドル)。

```
uv run --env-file .env python experiments/eval_glass_cards.py
uv run --env-file .env python experiments/eval_glass_cards.py --trace experiments/traces/<ファイル>.json   # 保存した会話で比べる
```

## Worker で使う

使い方は2つある。コードは同じで、設定で決まる。どちらも設定しなければ、グラス用の入口は開かない。

| | 招待制(知り合いやベータ登録した人が使う) | 1人用(自分のサーバーを立てる) |
|---|---|---|
| 設定 | `GLASS_INVITE=1` | `GLASS_TOKEN`。両方あれば、こちらになる |
| 端末の登録 | サービス提供者が送る招待リンクを開き、グラスに出た8文字のコードを入れる | `/glass/join` を開き、`GLASS_TOKEN` とコードを入れる |
| 使える量 | 1人ごとの月の上限と、全体の月の上限 | 全体の月の上限 |
| 端末を止める | 管理画面 `/admin` で、端末か利用者ごと | `GLASS_TOKEN` を変える。すべての端末が止まる |

設定の手順は `worker/README.md` にある。1人用では、`GLASS_TOKEN` をそのまま接続に使うこともできる(シミュレーターや手元の確認用)。

Worker は、ブラウザの確認画面も `/glass/check/` で配信する。「コードで登録」を押すと、グラスの端末と同じ手順で登録できる。

ローカル版(`uv run sidekick`)には、コードでの登録と月の上限がない。`GLASS_TOKEN` だけで使う。

## 入口の仕様

`pair` のほかは、すべて `Authorization: Bearer <端末のトークン>` が要る。

| パス | 動作 |
|---|---|
| `POST /glass/api/pair` | 登録を始める。端末のトークンと、画面に出すコードを返す(10分有効)。トークンは、登録が済むまで使えない |
| `GET /glass/api/pair` | 登録の状態を返す。`waiting`、`ready`、`expired` のどれか |
| `POST /glass/api/utterance` | 発話を渡す。形は Web 版の `/api/utterance` と同じ |
| `GET /glass/api/events` | 表示に要る項目だけの状態を、SSE で配信する |
| `POST /glass/api/reset` | 新しい会話にする |
| `POST /glass/api/stt-key` | `{"provider": "soniox"}` を渡すと、1回だけ使える一時キーを返す。1本で10分まで聞き取れ、その先は、アプリが次のキーで続ける |

使えないときは `{"error": "..."}` を返す。上限に達したときは 429 で、`quota_user`(本人の月の上限)か `quota_total`(全体の月の上限)。登録されていない、または止められた端末は 401。

## 機種の接続部分で書くこと

```js
const app = createSidekick({ config, token, screen: SCREENS.even, onFrame, platform });
app.start();             // 聞き取りを始める。マイクの音声は app.sendAudio(pcm) に渡す
app.stop();
app.newConversation();
app.resume();            // アプリが裏から戻ったとき
app.setDeviceError(text); // マイクの異常などを状態の行に出す。"" で消す
```

`createSidekick` に `stateText`(`connecting`・`listening`・`stopped` の文)を渡すと、状態の行に聞き取りの状態も出る。`onUnauthorized` は、トークンが使えないと分かったとき(401)に1回だけ呼ばれる。ここで登録に戻る。

| つなぐもの | Even G2 | Rokid(AIUI) |
|---|---|---|
| マイク → `sendAudio`(PCM 16 kHz・16 bit・モノラル) | `audioControl` の音声 | `getUserMedia` と `MediaRecorder`。WAV で届くので、変換する(`rokid/app/lib/`) |
| `onFrame` → 描画(行分けは済んでいる) | テキストのコンテナ。状態の行だけ `textColor` で暗くする | `text`。状態の行だけ不透明度を下げる(`rokid/app/pages/index/index.ink`) |
| 登録 → `pair`(`common/pair.js`)。コードを画面に出し、返ったトークンを保存する | 初回と、401 のとき | 初回と、401 のとき |
| 操作 → `newConversation` | メニュー(タップのあとに長押し) | タップ、スワイプ |
| トークンの保存 | `bridge.setLocalStorage`。スマホの画面で、直接入れることもできる | `localStorage`。アプリを開くときの引数で、直接渡すこともできる |
| `platform.openEvents` | `XMLHttpRequest`(`even/events.js`)。既定の `fetch` は、Linux のシミュレーターで表示が遅れる | 既定の `openFetchEvents` に、打ち切りの時間を延ばす設定を渡す |
| 復帰 → `resume` | 音声が途切れて、戻ったとき | 画面が再び点いたとき |

## 画面の割り付け

1画面に、カードを新しい順に3件まで出す。会話中にめくる操作はさせず、全文が入らない古いカードは出さない(`layout.js`)。両機種で3件が入るのは、見出し15字なら本文65字まで、見出し20字なら本文58字まで。

| | Even G2 | Rokid(AIUI) |
|---|---|---|
| 画面 | 576×288 | 480×352 |
| 文字の大きさ | 全角20px、行の高さ27px。ファームウェアで固定 | 18px を仮の値とする。CSS で変えられる(公式の本文は15px) |
| 1行 | 全角28字 | 全角25字 |
| 行数 | カード9行 + 状態1行 | カード12行 + 状態1行 |

G2 では文字の大きさも太さも変えられないので、見出しを別の行にせず、「・見出し：本文」と続けて書く。2行目からは1字下げる。カードの区切りは「・」で分かるので、空行は入れない。Rokid の文字の大きさは、確認画面で 15・18・20px を切り替えて比べられる。

## デモ動画を撮る

会話とグラスの画面を並べて再生し、動画にする。グラスに出す行とページは、実際の共通部品(`common/`)が決める。カードの内容や画面の割り付けを変えたら、同じコマンドで撮り直す。

最初に一度だけ、用意する。ffmpeg と日本語のフォント(`fonts-noto-cjk` など)も要る。
```
cd glass/demo
npm install && npx playwright install chromium
```
入っている Chromium を使うなら、2つ目は要らない。撮るときに `CHROMIUM=/usr/bin/chromium` のように場所を渡す。

**見本を撮る**(費用なし)。会話も応答も、台本 `script.json` に書いたものを使う。
```
node film.mjs                    # out/even.mp4 と out/even.gif
node film.mjs --device rokid
```

**実際の応答で撮る**。サーバーを `ANTHROPIC_API_KEY` と `GLASS_TOKEN` ありで動かし、台本の会話を実際の間隔で送って、返ってきたカードと待ち時間を記録する。1回ごとに Claude API の費用がかかる。
```
GLASS_TOKEN=... node record.mjs out/run.json
node film.mjs out/run.json --out out/real
```
- 記録を始めるときに会話を新しくするので、サーバーに残っていた会話は消える
- モックで動くサーバー、エラー、カードが0件のときは、記録を保存しない
- 送るのは台本の文字で、音声認識は通さない。話している途中の文字も、アプリと同じ条件で送る

**登録の流れを撮る**(費用なし、Even G2 だけ)。招待を作り、グラスにコードが出て、スマホで登録し、グラスが「聞き取り中」に変わるまで。使っているところは、上の `film.mjs` の動画に分ける。リポジトリの一番上で `uv run python worker/local.py` を動かしてから、別の端末で撮る。
```
node signup.mjs                  # out/signup.mp4 と out/signup.gif
```
- 台本は使わない。管理画面、登録ページ、Even G2 のアプリ(`even/app.js`)を、動いているサーバーにつないで操作する。ページを開く待ちだけを省く
- 撮影用の利用者「友人A」を作り、終わったら消す。ほかの利用者の呼び名は写らない。全体の使用量の金額は写る

台本か、記録した応答か、登録の画面かは、動画の下に常に出る。見本を、実際の動作として見せない。

撮る前に見るだけなら、確認画面と同じ方法で `glass` を配信し、`http://localhost:5173/demo/` を開く(`?device=rokid`、`?run=out/run.json`)。

会話を変えるときは、`script.json` の `lines` を書き換える(`at` は話し始めの秒数)。実在の人の会話や、個人情報を入れない。見本では、`views` の応答と時刻も合わせて直す。調べ始め(`processing`)からカードまでは、Web 版の実測の平均に合わせて4.5秒にしてある。速く見せるために縮めない。

リポジトリの README のトップには、`docs/demo-glass.gif` を、「グラスで使い始める」には、登録の流れの `docs/demo-signup.gif` を載せている。差し替えるときは、撮った GIF を同じ名前で上書きし、README の説明も合わせて直す(実際の応答で撮ったら、台本だという説明を外す)。10MB を超えるなら、`video.mjs` の `GIF_WIDTH` を下げるか、台本を短くする。MP4 は、GitHub の編集画面に置いて添付にする(10MB まで。有料プランのリポジトリは100MB まで)。

## 実機が届いたら見る箇所

| 確かめること | だめなときに直す箇所 |
|---|---|
| 文字の大きさと行数が、横目で読めるか。行の右端が欠けたり、余分に折り返したりしないか | `layout.js` の `SCREENS`(幅、行数、文字の大きさ)。Rokid の半角の幅は見積もりなので、先に見る |
| 状態の配信(SSE)が続くか | `platform.openEvents`。逐次受信できなければ、サーバーに WebSocket の入口を足す |
| STT の WebSocket がつながるか(Rokid はスマホの回線) | `platform.WebSocket`。つながらなければ、Rokid は代替案(Android アプリ) |
| スマホをロックしたまま、短い会話(仮に5分)の間続くか。止まっても、1操作で再開できるか | 復帰の処理(`resume`)。どちらもできなければ、使い方か構成を見直す |
| 10分ごとの一時キーの切り替えで、話が欠けないか | `stt.js` の `expired` の処理。欠けるなら、切れる前に次をつなぐ |
| 発話の切れ目と、暫定の文字の間隔が合うか | `soniox.js` の開始メッセージ、`utterance.js` の先頭の定数 |
| グラスのマイクの音で、認識の精度が足りるか | `soniox.js` の設定。足りなければ、事業者を足す(`stt.js` の `PROVIDERS` と `glass.py`) |
