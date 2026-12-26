# Sidekick の Cloudflare Worker(ホスト版)

ローカル版(FastAPI)と、同じ共通ロジック(`src/sidekick/session.py` など)を使う、薄い入口。設計の理由は `docs/architecture.md`、調べた記録は `docs/research/`。

- Worker: Cloudflare Access の JWT を検証 → 利用者の仮名ID の Durable Object へ。画面(静的ファイル)もここを通す。
- Durable Object `UserSession`: 利用者ごとに1つ。共通ロジックの `Session` を、**厳格モード固定**で持つ。SSE(15秒ごとの ping)で配信。
- 指標: Analytics Engine(`sidekick_metrics`)。中身(発話・検索語・カード・URL)は入れない。項目の順番は `src/sidekick/metrics.py` の `RUN_DOUBLES` / `UTT_DOUBLES`。
- Durable Object `Registry`: 1つだけ。グラスの利用者の登録と、月ごとの使用量を SQL に保存する(`src/sidekick/accounts.py`)。招待と端末のトークンは、ハッシュだけを持つ。会話の中身は受け取らない。
- 会話はメモリだけに置き、接続が無くなると、DO が休止して消える。`observability` は無効。

## ローカルで試す
リポジトリの `.env` に `ANTHROPIC_API_KEY` と `SONIOX_API_KEY` を入れて、一番上で実行する。
```bash
uv run python worker/local.py
```
共通ロジックのコピー(生成物)、`npm` の部品、起動までを続けて行い、招待制で動かす。`http://localhost:8788/admin` で招待を作る。何をどう確かめるかは `glass/VERIFY.md` にある。

- 自分の `wrangler.local.jsonc` と `.dev.vars` は使わない。Cloudflare には何も出さない
- 登録と使用量は `worker/.wrangler/state/` に残る
- `--stt-key-sec 60` を付けると、一時キー1本で聞き取れる時間(`STT_KEY_SEC`)が60秒になる。切り替えを短い時間で確かめるときに使う

手元でログインを省けるのは、`ACCESS_AUD` と `ACCESS_TEAM_DOMAIN` が空で、`DEV_USER` があるときだけ。`DEV_USER` は配備先に入れない。

## 配備し直す

コードを新しくしたあとは、リポジトリの一番上で次を実行する。

```bash
git pull
( set -a; . ~/.config/sidekick/cloudflare.env; uv run python worker/deploy.py )
```

`cloudflare.env` は、Cloudflare の API トークンを `CLOUDFLARE_API_TOKEN=...` の形で書いたファイル。リポジトリの外に置き、`chmod 600` で自分だけが読めるようにする。外側の `( )` があるので、トークンは配備の間だけ使われ、端末には残らない。

`deploy.py` は、自分の設定 `worker/wrangler.local.jsonc` を確かめ、共通ロジックのコピー、`npm` の部品、配備までを続けて行う。Access の値が空のとき、または `wrangler.jsonc` に足された設定が写っていないときは、理由を出して止まる。配備せずに確かめるだけなら、`--dry-run` を付ける。

トークンに要る権限は2つ。

| 範囲 | 権限 | 使うところ |
|---|---|---|
| アカウント | Workers の Edit。はじめて配備するときは Admin(Edit では Worker を作れない) | コードと設定 |
| 自分のドメイン | Workers Routes の Edit | `routes` に書いたドメイン。アカウントの権限の一覧には出ないので、ドメインを範囲にしたポリシーを別に足す。`workers.dev` だけなら要らない |

ドメインの権限がないと、コードは上がり、最後に `Custom domains` の `No access to the specified resource` で止まる。権限を足して、もう一度実行すればよい。

見本の `wrangler.jsonc` では配備できないように止めてある。見本で配備すると、自分の設定と `name` が違えば別の Worker ができ、同じなら、すべての画面が 403 になる。

- 会話はメモリにしかないので、配備すると、進行中の会話は消える。登録と使用量は残る
- `Registry` を足した版より前には、Cloudflare のロールバックで戻せない([制限](https://developers.cloudflare.com/workers/versions-and-deployments/rollbacks/))。不具合は、コードを直して配備し直す

## はじめて配備する

招待制(知り合いが使う)と1人用(自分だけが使う)の違いは `glass/README.md` の「サーバーの種類とつなぎ方」にある。Cloudflare の有料プラン(月5ドル)が要る。無料プランの CPU の上限(1回 10 ms)には、収まらない見込み。

1. **事業者のキー**: Anthropic と Soniox で、配備用のキーを手元用とは別に作る。どちらの管理画面でも、月の上限を入れる。Sidekick の数え方に誤りがあっても、ここで止まる。
2. **自分の設定**: `worker/wrangler.jsonc` を `worker/wrangler.local.jsonc` に写す。Git に入らない。招待制なら、`vars` に `"GLASS_INVITE": "1"` を足す。自分のドメインを使うなら、`workers_dev` を `false` にして、次を足す。
   ```
   "routes": [{ "pattern": "sidekick.example.com", "custom_domain": true }],
   ```
3. **最初の配備**: 上の権限を持つ API トークンを作って `cloudflare.env` に書き、上の「配備し直す」の `deploy.py` に `--first` を付けて実行する。`--first` は、Access の値が空でも配備する。この時点では、すべての画面が 403 になる。
4. **Access**: Zero Trust(無料プランで足りる)→ Access controls → Applications で、Self-hosted のアプリケーションを作る。
   - ドメインは 2. と同じもの。ポリシーは、許可するメールだけ。ログイン方法は GitHub か Google、セッションは1か月
   - Destinations → Public path overrides → Manage public paths に `/glass/*` を足す([説明](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/app-paths))。グラスのアプリはログイン画面を通せないので、ここだけを外す。Worker もすべてのパスで JWT を検証するので、広く外しすぎても、ほかの画面は 403 になる
   - Team domain(`xxx.cloudflareaccess.com` の `xxx`)と Application Audience (AUD) tag を、`wrangler.local.jsonc` の `ACCESS_TEAM_DOMAIN` と `ACCESS_AUD` に入れる。アプリケーションを作り直すと、AUD tag は変わる
5. **シークレット**: 下の表の必要なものを、`worker/` で1つずつ入れる。値は、聞かれてから貼る。
   ```bash
   npx wrangler secret put ANTHROPIC_API_KEY -c wrangler.local.jsonc
   ```
6. **配備し直す**: 上の手順を、`--first` を付けずに実行する。
7. **確認**: ログインしていないブラウザで、`/glass/join` は開き、`/` と `/admin` は Access のログイン画面になること。`/glass/api/reset` への POST が 401 になること。自分のドメインを使うなら、`workers.dev` の URL が無効なこと。
8. **使い始める**: 招待制なら、`/admin` で呼び名と月の上限を入れ、出てきた招待リンクを本人に送る。リンクは3日で切れ、1台を登録すると使えなくなる。1人用なら、`/glass/join` で `GLASS_TOKEN` と、グラスに出たコードを入れる。

## 設定

変数は `wrangler.local.jsonc` の `vars` に書き、配備し直すと反映される。シークレットは、入れるとすぐ反映されるが、1〜2分は前の値で動くことがある。

| 名前 | 種類 | 招待制 | 1人用 | 内容 |
|---|---|---|---|---|
| `ACCESS_TEAM_DOMAIN`、`ACCESS_AUD` | 変数 | 必須 | 必須 | Access の値 |
| `ANTHROPIC_API_KEY` | シークレット | 必須 | 必須 | Anthropic のキー |
| `SONIOX_API_KEY` | シークレット | 必須 | 必須 | Soniox のキー |
| `METRICS_SALT` | シークレット | 必須 | 必須 | 仮名 ID を作るための長い乱数(`openssl rand -hex 32`)。変えると、別の利用者として扱われる |
| `GLASS_INVITE` | 変数 | `1` | 入れない | 招待制にする |
| `ADMIN_EMAIL` | シークレット | 必須 | 不要 | 管理画面を使う人が、Access でログインするメール。なければ、管理画面は開かない |
| `GLASS_TOKEN` | シークレット | 入れない | 必須 | 24文字以上の乱数(`openssl rand -hex 24`)。覚えやすい言葉にしない |
| `GLASS_USER` | シークレット | 使わない | 任意 | Access でログインするメール。入れると Web 版の画面と同じ会話になる |
| `TOTAL_LIMIT_USD` | 変数 | 任意 | 任意 | 全体の月の上限(ドル)。既定は50 |
| `MAX_STT_KEYS_PER_HOUR` | 変数 | 任意 | 任意 | 1人が1時間に受け取れる一時キーの本数。既定は30 |
| `MAX_RUNS_PER_MIN`、`MAX_SEARCHES_PER_HOUR` | 変数 | 任意 | 任意 | 1人あたりの、1分の解析と1時間の検索の回数。見本は20と150 |
| `KILL_SWITCH` | シークレット | 緊急時だけ | 緊急時だけ | `1` を入れると、すべて 503 で止まる。配備は要らない。戻すときは `npx wrangler secret delete KILL_SWITCH -c wrangler.local.jsonc` |

使用量は、Web 検索の回数、Claude のトークン、音声認識の時間を、`accounts.py` の単価で金額に直して数える。音声はサーバーを通らず、実際の長さが分からないので、一時キー1本につき10分を使ったものとして数える。月は協定世界時で変わる(日本時間では1日の9時)。単価やモデルを変えたら、`accounts.py` も直す。Web 版の画面だけを使った分は、数えない。

## 検査

どれも費用はかからない。
- `uv run python tests/test_accounts.py`(登録と上限)、`tests/test_worker_glass.py`(グラス用の入口の経路)、`tests/test_deploy.py`(配備の前の確認)
- `uv run python tests/test_leak.py`、`tests/test_access.py`(共通ロジック)
- Worker 版の漏れの検査: dev を起動し、秘密の文字列を含む発話を、SSE を開いたまま送り、`/api/trace` と、dev のログ全体に出ないことを確かめる(2026-11-29 に実施、0件)
