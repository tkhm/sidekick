# Sidekick の Cloudflare Worker(ホスト版)

ローカル版(FastAPI)と、同じ共通ロジック(`src/sidekick/session.py` など)を使う、薄い入口。設計の理由は `docs/research/` と `docs/architecture.md`。

- Worker: Cloudflare Access の JWT を検証 → 利用者の仮名ID の Durable Object へ。画面(静的ファイル)もここを通す。
- Durable Object `UserSession`: 利用者ごとに1つ。共通ロジックの `Session` を、**厳格モード固定**で持つ。SSE(15秒ごとの ping)で配信。
- 指標: Analytics Engine(`sidekick_metrics`)。中身(発話・検索語・カード・URL)は入れない。項目の順番は `src/sidekick/metrics.py` の `RUN_DOUBLES` / `UTT_DOUBLES`。
- Durable Object `Registry`: 1つだけ。グラスの利用者の登録と、月ごとの使用量を SQL に保存する(`src/sidekick/accounts.py`)。招待と端末のトークンは、ハッシュだけを持つ。会話の中身は受け取らない。
- 会話はメモリだけ。接続が無くなると、DO が休止して消える。ストレージに書かない。`observability` は無効。

## ローカルで試す
リポジトリの `.env` に `ANTHROPIC_API_KEY` と `SONIOX_API_KEY` を入れて、一番上で実行する。
```bash
uv run python worker/local.py
```
共通ロジックのコピー(生成物)、`npm` の部品、起動までを続けて行い、招待制で動かす。`http://localhost:8788/admin` で招待を作る。何をどう確かめるかは `glass/VERIFY.md` にある。

- 自分の `wrangler.local.jsonc` と `.dev.vars` は使わない。Cloudflare には何も出さない
- 登録と使用量は `worker/.wrangler/state/` に残る
- `--stt-key-sec 60` を付けると、一時キー1本で聞き取れる時間(`STT_KEY_SEC`)が60秒になる。切り替えを短い時間で確かめるときに使う

`ACCESS_AUD` / `ACCESS_TEAM_DOMAIN` が空のときだけ、`DEV_USER` を認める。本番では、必ず Access の値を入れる(空のままなら、すべて 403)。

## 本番に出す(一度だけの設定は、ダッシュボードで)
1. **Anthropic**: ホスト用の別キーを、月の上限つきで作る。
2. **配備**: `uv run python worker/sync_core.py && cd worker && WRANGLER_SEND_METRICS=false uvx --from workers-py pywrangler deploy`。`CLOUDFLARE_API_TOKEN` と `CLOUDFLARE_ACCOUNT_ID` を、環境に置いて実行する(Pi では `~/.config/sidekick/cloudflare.env`、600。deploy 後は `shred -u` で消す)。
3. **シークレット**: `npx wrangler secret put ANTHROPIC_API_KEY` と `npx wrangler secret put METRICS_SALT`(長い乱数。仮名IDの塩)。
4. **カスタムドメイン**: Worker → Settings → Domains & Routes で、`sidekick.example.com`(例)を追加する。
5. **Access**: Zero Trust → Access → Applications → Self-hosted。ドメインは 4. と同じ、ポリシーは、許可するメールだけ。ログイン方法は GitHub / Google(ワンタイムPINは使わない)、セッションは 1 か月。作った後の **Team domain**(`xxx` の部分)と **Application Audience (AUD) tag** を、`wrangler.jsonc` の `vars`(`ACCESS_TEAM_DOMAIN`, `ACCESS_AUD`)に入れて、再 deploy する。
6. **確認**: ログインしていない状態で開くと、Access のログイン画面になること。`workers.dev` の URL が無効なこと。Workers Logs(observability)が無効なこと。
7. **費用の保護**: Spend limits / Budget alerts(設定済み)。解析の回数・検索の回数の上限は `vars`(`MAX_RUNS_PER_MIN`, `MAX_SEARCHES_PER_HOUR`)。**緊急停止**は、変数 `KILL_SWITCH=1` を入れる(すべて 503)。

## グラスで使えるようにする
使い方の違いは `glass/README.md` にある。先に「本番に出す」を済ませる。`wrangler.local.jsonc` を使っているなら、`wrangler.jsonc` の `assets`、`durable_objects`、`migrations`、`ratelimits`、`vars` の変更を写す。

| 名前 | 種類 | 招待制 | 1人用 | 内容 |
|---|---|---|---|---|
| `SONIOX_API_KEY` | シークレット | 必須 | 必須 | Soniox のキー |
| `GLASS_INVITE` | 変数 | `1` | 入れない | 招待制にする |
| `ADMIN_EMAIL` | シークレット | 必須 | 不要 | 管理画面を使う人が、Access でログインするメール。なければ、管理画面は開かない |
| `GLASS_TOKEN` | シークレット | 入れない | 必須 | 24文字以上の乱数(`openssl rand -hex 24`)。覚えやすい言葉にしない |
| `GLASS_USER` | シークレット | 使わない | 任意 | Access でログインするメール。入れると Web 版と同じ会話になる |
| `TOTAL_LIMIT_USD` | 変数 | 任意 | 任意 | 全体の月の上限(ドル)。既定は50 |
| `MAX_STT_KEYS_PER_HOUR` | 変数 | 任意 | 任意 | 1人が1時間に受け取れる一時キーの本数。既定は30 |

1. **費用の上限を、事業者側にも付ける**: Anthropic と Soniox の管理画面で、月の上限を入れる。Sidekick の数え方に誤りがあっても、ここで止まる。
2. **Access**: `/glass/` 以下だけをログインなしで開けるようにする。Zero Trust → Access controls → Applications で、いまの Self-hosted のアプリケーションを開き、Destinations → Public path overrides → Manage public paths に `/glass/*` を足して保存する([説明](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/app-paths))。`workers.dev` の URL でも使える。`/admin` を含むほかのパスは、Access で守られたままになる。Worker もすべてのパスで JWT を検証するので、広く外しすぎても、ほかの画面は 403 になる。
3. **配備して確認**: ログインしていない状態で、`/glass/join` は開き、`/` と `/admin` はログイン画面になること。`/glass/api/reset` への POST が 401 になること。
4. **招待制なら**: `/admin` で呼び名と月の上限を入れ、出てきた招待リンクを本人に送る。リンクは3日で切れ、1台を登録すると使えなくなる。**1人用なら**: `/glass/join` で `GLASS_TOKEN` と、グラスに出たコードを入れる。

使用量は、Web 検索の回数、Claude のトークン、音声認識の時間を、`accounts.py` の単価で金額に直して数える。音声はサーバーを通らず、実際の長さが分からないので、一時キー1本につき10分を使ったものとして数える。月は協定世界時で変わる(日本時間では1日の9時)。単価やモデルを変えたら、`accounts.py` も直す。Web 版の画面だけを使った分は、数えない。

## 検査
- `uv run python tests/test_accounts.py`(登録と上限) / `tests/test_worker_glass.py`(グラス用の入口の経路)。費用なし。
- `uv run python tests/test_leak.py` / `tests/test_access.py`(共通ロジック。費用なし)。
- Worker 版の漏れの検査: dev を起動し、秘密の文字列を含む発話を、SSE を開いたまま送り、`/api/trace` と、dev のログ全体に出ないことを確かめる(2026-11-29 に実施、0件)。

## 現在の配備(2026-12-26)
- Worker 名 `sidekick`、公開は自分のドメインのサブドメイン(Access をかけてある)。`workers.dev` は無効。招待制で動かし、ログインなしで開くのは `/glass/` 以下だけ。
- 自分のドメインは、`wrangler.local.jsonc` に `"workers_dev": false, "routes": [{ "pattern": "sidekick.example.com", "custom_domain": true }]` と書いて配備した。Access は、同じアプリケーションに Public hostname を足した。新しく作ると、AUD tag が変わる。
- Access の Team domain と AUD tag は、`wrangler.jsonc` の `vars` に自分の値を入れる。実値は Git に入れず、Git 管理外の `wrangler.local.jsonc`(`wrangler.jsonc` のコピー)に置き、`wrangler deploy -c wrangler.local.jsonc` で配備する。シークレットは `ANTHROPIC_API_KEY`、`METRICS_SALT`、`SONIOX_API_KEY`、`ADMIN_EMAIL`。
- `Registry` を足した版より前には、Cloudflare のロールバックで戻せない([制限](https://developers.cloudflare.com/workers/versions-and-deployments/rollbacks/))。不具合は、コードを直して配備し直す。
- シークレットを入れ替えた直後は、前の値で動くことがある。1〜2分待って、アプリを開き直す。
- 未実施: Analytics Engine の集計の確認。
