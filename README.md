# Sidekick

対面の会話の横で、画面をちらっと見るだけで、会話を助ける情報が出る個人用エージェント。
会話を聞き取り、「調べる価値がある」と判断したときだけ検索して、出典つきの短いカードを出す。

![会話が進むにつれて、調べた情報がスマートグラスの画面に出る見本](docs/demo-glass.gif)

スマートグラス(Even G2)に出したときの見本。会話も応答も台本で、調べる時間は Web 版の実測の平均(約4.5秒)に合わせてある。グラス用は試作中で、実機ではまだ動かしていない(`glass/README.md`)。

設計は [docs/architecture.md](docs/architecture.md)(要求・ASR・モデル・ADR)。設計判断の理由は、そこの ADR に書いてある。グラス用の設計は [docs/glass/architecture.md](docs/glass/architecture.md)。`experiments/` は、実験用のスクリプトと評価データ(詳しくは `experiments/README.md`)。

## 動かす

```
cp .env.example .env     # ANTHROPIC_API_KEY を入れる(.env は Git に入らない)
uv run sidekick          # http://127.0.0.1:8000
```

マイクは、`localhost` か HTTPS でのみ使える。Chrome か Safari で使う(Firefox は音声認識に非対応)。
別の端末から使うときは、SSH トンネル(`ssh -L 8000:localhost:8000 <ホスト>`)が簡単。

## グラスで使い始める(試作中)

サービス提供者が利用者ごとに招待を作り、使う人がグラスを1台ずつ登録する。

1. サービス提供者が、管理画面で招待リンクを作り、使う人に送る
2. 使う人が、グラスのアプリを開く。グラスに登録コードが出る
3. スマホのブラウザで招待リンクを開き、音声と文字の送り先を確かめて、コードを入れる。数秒でグラスが「聞き取り中」に変わる

![招待を作り、グラスに出たコードをスマホで入れると、グラスが聞き取り中に変わる](docs/demo-signup.gif)

管理画面、登録ページ、Even G2 のアプリを、手元のサーバーで実際に動かして撮った。グラスの画面は、実機ではなく寸法を合わせた再現。サーバーの用意は `worker/README.md`、手元での試し方は `glass/VERIFY.md` にある。

## 画面

| URL | 用途 |
|---|---|
| `/` | **会話ビュー**。会話中に横目で見る。カード3件まで、カード全体が出典へのリンク。🎤で聞き取り、↻で新しい会話 |
| `/detail` | 詳しい画面。場面(きっかけの発話と、その時のカード)を全文で見る |
| `/trace` | **処理の流れ(デバッグ)**。発話から検索・カードが出るまでの時間軸と表。「この結果を保存」で記録 |

## 構成

- `src/sidekick/app.py`: Session(発話の受付、解析を起こす条件、重複の除去、カードの統合)、API、SSE
- `src/sidekick/llm.py`: 判定(検索なし) → 調査(検索あり)。プロンプトもここ
- `src/sidekick/images.py`: カードの画像(og:image)の取得
- `src/sidekick/static/`: 画面(素の HTML/JS)

## 実験と評価

| 道具 | 用途 |
|---|---|
| `experiments/` | 実験用のスクリプトと評価データ。個人の実験ノートは Git に入れない(`experiments/README.md`) |
| `experiments/traces/` | 試験の記録(自動保存。会話の文字を含むので Git 管理外) |
| `scripts/summarize_trace.py <trace>` | 回数・費用・遅れの集計(会話の文字を含まない) |
| `experiments/replay.py <trace> "<メモ>" [倍速]` | 保存した入力を、元のタイミングで再生して、設計の前後を比べる |
| `experiments/eval_triage.py` | 判定の評価(調べるべき/調べない会話の正解率)。基準を変えたら回す |
| `experiments/bench_research.py` | 調査の設定比較 |

判定の基準を調整するときは、**検索しすぎとしなさすぎの両方**を、評価セットと、保存した2つの実入力の再生で確認する。

## 主な設定(環境変数)

`SIDEKICK_MODEL`、`SIDEKICK_TRIAGE_THINKING`、`SIDEKICK_RESEARCH_THINKING`、`SIDEKICK_MIN_NEW_CHARS`、`SIDEKICK_MIN_GAP_SEC`、`SIDEKICK_MIN_UPDATE_GAP_SEC`、`SIDEKICK_NEW_CONVERSATION_MIN`。既定と理由は ADR を参照。

## ライセンス

MIT License([LICENSE](LICENSE))。使っているライブラリと外部サービスには、それぞれのライセンスと規約が適用される。
