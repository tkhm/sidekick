# Sidekick

対面の会話の横で、画面をちらっと見るだけで、会話を助ける情報が出る個人用エージェント。
会話を聞き取り、「調べる価値がある」と判断したときだけ検索して、出典つきの短いカードを出す。

![会話が進むにつれて、調べた情報がスマートグラスの画面に出る見本](docs/demo-glass.gif)

スマートグラス(Even G2)に出したときの見本。会話も応答も台本で、調べる時間は実測の平均(約4.5秒)に合わせてある。

Even G2 と Rokid Glasses の2機種で試作中。公式シミュレーターでは動き、実機ではまだ動かしていない。

## グラスで使い始める(試作中)

サービス提供者が利用者ごとに招待を作り、使う人がグラスを1台ずつ登録する。

1. サービス提供者が、管理画面で招待リンクを作り、使う人に送る
2. 使う人が、グラスのアプリを開く。グラスに登録コードが出る
3. スマホのブラウザで招待リンクを開き、音声と文字の送り先を確かめて、コードを入れる。数秒でグラスが「聞き取り中」に変わる

![招待を作り、グラスに出たコードをスマホで入れると、グラスが聞き取り中に変わる](docs/demo-signup.gif)

管理画面、登録ページ、Even G2 のアプリを、手元のサーバーで実際に動かして撮った。グラスの画面は、実機ではなく寸法を合わせた再現。サーバーの用意は `worker/README.md`、手元での試し方は `glass/README.md` にある。

## 読む場所

| したいこと | 場所 |
|---|---|
| 設計と、その理由を知る | [docs/architecture.md](docs/architecture.md)。具体的な値と作る順序は [docs/development.md](docs/development.md) |
| グラスのアプリを動かす | [glass/README.md](glass/README.md) |
| サーバーを Cloudflare に置く | [worker/README.md](worker/README.md) |
| 手元で、本物の音声認識と Claude を通して確かめる | [glass/VERIFY.md](glass/VERIFY.md) |
| 判定やカードの基準を変えて比べる | [experiments/README.md](experiments/README.md) |

## Web 版の画面を動かす

グラスより先に作った、ブラウザだけで使う画面。いまはグラスが主で、今後消す予定。

```
cp .env.example .env     # ANTHROPIC_API_KEY を入れる(.env は Git に入らない)
uv run sidekick          # http://127.0.0.1:8000
```

マイクは、`localhost` か HTTPS でのみ使える。Chrome か Safari で使う(Firefox は音声認識に非対応)。
別の端末から使うときは、SSH トンネル(`ssh -L 8000:localhost:8000 <ホスト>`)が簡単。

| URL | 用途 |
|---|---|
| `/` | **会話ビュー**。会話中に横目で見る。カード3件まで、カード全体が出典へのリンク。🎤で聞き取り、↻で新しい会話 |
| `/detail` | 詳しい画面。場面(きっかけの発話と、その時のカード)を全文で見る |
| `/trace` | **処理の流れ(デバッグ)**。発話から検索・カードが出るまでの時間軸と表。「この結果を保存」で記録 |

## 構成

- `src/sidekick/`: サーバー。`session.py`(会話の状態、解析を起こす条件、カードの統合)、`dedupe.py`(検索語の重複の除去)、`llm.py`(判定と調査、プロンプト)、`glass_llm.py`(グラス用のカードの基準)、`accounts.py`(利用者の登録と上限)
- `src/sidekick/app.py`: 手元で動かすときの入口(FastAPI)。`static/` は Web 版の画面
- `worker/`: Cloudflare で動かすときの入口
- `glass/`: グラス用アプリ。2機種の共通部品、機種別のアプリ、ブラウザの確認画面

## 主な設定(環境変数)

`SIDEKICK_MODEL`、`SIDEKICK_TRIAGE_THINKING`、`SIDEKICK_RESEARCH_THINKING`、`SIDEKICK_MIN_NEW_CHARS`、`SIDEKICK_MIN_GAP_SEC`、`SIDEKICK_MIN_UPDATE_GAP_SEC`、`SIDEKICK_NEW_CONVERSATION_MIN`。既定と理由は ADR を参照。

## ライセンス

MIT License([LICENSE](LICENSE))。使っているライブラリと外部サービスには、それぞれのライセンスと規約が適用される。
