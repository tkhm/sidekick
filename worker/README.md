# Sidekick の Cloudflare Worker(ホスト版)

ローカル版(FastAPI)と、同じ共通ロジック(`src/sidekick/session.py` など)を使う、薄い入口。設計の理由は `docs/research/` と `docs/architecture.html`。

- Worker: Cloudflare Access の JWT を検証 → 利用者の仮名ID の Durable Object へ。画面(静的ファイル)もここを通す。
- Durable Object `UserSession`: 利用者ごとに1つ。共通ロジックの `Session` を、**厳格モード固定**で持つ。SSE(15秒ごとの ping)で配信。
- 指標: Analytics Engine(`sidekick_metrics`)。中身(発話・検索語・カード・URL)は入れない。項目の順番は `src/sidekick/metrics.py` の `RUN_DOUBLES` / `UTT_DOUBLES`。
- 会話はメモリだけ。接続が無くなると、DO が休止して消える。DO の SQL・ストレージは使わない。`observability` は無効。

## ローカルで試す
```bash
uv run python worker/sync_core.py          # 共通ロジックのコピーを作る(生成物。毎回、dev/deploy の前に)
cd worker && npm install
printf 'ANTHROPIC_API_KEY=...\nDEV_USER=dev@example.com\n' > .dev.vars   # Git の管理外
uvx --from workers-py pywrangler dev --port 8788
```
`ACCESS_AUD` / `ACCESS_TEAM_DOMAIN` が空のときだけ、`DEV_USER` を認める。本番では、必ず Access の値を入れる(空のままなら、すべて 403)。

## 本番に出す(一度だけの設定は、ダッシュボードで)
1. **Anthropic**: ホスト用の別キーを、月の上限つきで作る。
2. **配備**: `uv run python worker/sync_core.py && cd worker && WRANGLER_SEND_METRICS=false uvx --from workers-py pywrangler deploy`。`CLOUDFLARE_API_TOKEN` と `CLOUDFLARE_ACCOUNT_ID` を、環境に置いて実行する(Pi では `~/.config/sidekick/cloudflare.env`、600。deploy 後は `shred -u` で消す)。
3. **シークレット**: `npx wrangler secret put ANTHROPIC_API_KEY` と `npx wrangler secret put METRICS_SALT`(長い乱数。仮名IDの塩)。
4. **カスタムドメイン**: Worker → Settings → Domains & Routes で、`sidekick.example.com`(例)を追加する。
5. **Access**: Zero Trust → Access → Applications → Self-hosted。ドメインは 4. と同じ、ポリシーは、許可するメールだけ。ログイン方法は GitHub / Google(ワンタイムPINは使わない)、セッションは 1 か月。作った後の **Team domain**(`xxx` の部分)と **Application Audience (AUD) tag** を、`wrangler.jsonc` の `vars`(`ACCESS_TEAM_DOMAIN`, `ACCESS_AUD`)に入れて、再 deploy する。
6. **確認**: ログインしていない状態で開くと、Access のログイン画面になること。`workers.dev` の URL が無効なこと。Workers Logs(observability)が無効なこと。
7. **費用の保護**: Spend limits / Budget alerts(設定済み)。解析の回数・検索の回数の上限は `vars`(`MAX_RUNS_PER_MIN`, `MAX_SEARCHES_PER_HOUR`)。**緊急停止**は、変数 `KILL_SWITCH=1` を入れる(すべて 503)。

## 検査
- `uv run python tests/test_leak.py` / `tests/test_access.py`(共通ロジック。費用なし)。
- Worker 版の漏れの検査: dev を起動し、秘密の文字列を含む発話を、SSE を開いたまま送り、`/api/trace` と、dev のログ全体に出ないことを確かめる(2026-11-29 に実施、0件)。

## 現在の配備(2026-11-29)
- Worker 名 `sidekick`、公開は既定の `https://<Worker名>.<自分のサブドメイン>.workers.dev`(Access をかけてある)。ログインなしの要求は、すべて Access のログイン画面へ転送される。
- Access の Team domain と AUD tag は、`wrangler.jsonc` の `vars` に自分の値を入れる。実値は Git に入れず、Git 管理外の `wrangler.local.jsonc`(`wrangler.jsonc` のコピー)に置き、`wrangler deploy -c wrangler.local.jsonc` で配備する。シークレットは `ANTHROPIC_API_KEY` と `METRICS_SALT`。
- 2026-11-29 に、重複判定の修正を含む版を配備し、iPhone で確認。
- 未実施: カスタムドメインへの移行(その後は `workers_dev` を false に)、実機(iPhone)での確認、Analytics Engine の集計の確認。
