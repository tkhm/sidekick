# 調査: Cloudflare Access で Workers を守る(認証・ログイン体験)

調査日: 2026-11-29(サブエージェントによる調査。公式ドキュメント中心。「確認済み」はエージェントの報告で、私は個別に再確認していない)。

## 結論の要約
- 守り方は、**Worker 単位の Access(All traffic)** が推奨。カスタムドメイン・workers.dev・プレビューURLに、まとめて認証がかかる(2026-08-14 の機能)。
- 抜け道を塞ぐ: wrangler 設定で `workers_dev: false` と **`preview_urls: false`**(workers.dev を無効にしても、Version/Preview URL は別に無効化が要る)。ダッシュボードだけの無効化は、次の `wrangler deploy` で元に戻る。Durable Object は、Worker のバインディング経由でしか呼べないので、DO 側に抜け道はない。
- **ヘッダーだけを信用しない**。検証済みの値だけを使う(後述)。
- セッションの上限は**1か月**。PIN を出さずに、GitHub/Google の「ボタン1回」以下で通せる。ただし、iPhone のホーム画面版(PWA)でのログイン、期限切れ時の POST の扱いは、実機で要確認。

## 1. 保護の方法(確認済み)
- 3種類: Worker 単位(`destinations:[{type:"worker",worker_id}]`)/アカウント全体(`all_workers` など)/ホスト名・パス単位(従来の Self-hosted application)。重なったときは、具体的な方が優先。
- **制約**: Worker 単位のポリシーは **WebSocket 非対応**(403)。SSE なら問題ない。WebSocket を使うなら、ホスト名単位にする。

## 2. Worker 側での利用者の識別と検証
- 新方式: `await ctx.access.getIdentity()` でメール等が取れる(JWT検証は不要)。**ただし、Static Assets を使う Worker では、`ctx.access` が渡されない**。Service Binding/RPC の先にも伝わらない。**Python Workers から呼べるかは、未確認**。
- 従来方式: **`Cf-Access-Jwt-Assertion` を検証**する(Cookie ではなくヘッダー)。JWKS は `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`。確認項目: `iss`(チームドメイン)、`aud`(アプリのAUD)、`exp`/`nbf`、`kid` で鍵を選ぶ。RS256。鍵は6週ごとにローテーション(旧鍵は7日有効)。JWKS をキャッシュし、未知の `kid` で取り直す。
- Python Workers では、JS の WebCrypto(`from js import crypto`)で検証するのが無難(推奨は推測)。PyJWT や cryptography の同梱は不確か。
- 利用者のキー: 小文字化したメールを、DO の名前(`idFromName`)に使う。DO 自身は、ヘッダーを見ない(識別子を引数で渡す)。

## 3. セッションとログイン体験
- グローバルセッション: 15分〜1か月。アプリ/ポリシー: 即時〜1か月。既定は24時間。**両方1か月にすると、IdP へのリダイレクトは、最大で月1回**。アプリトークンが切れても、グローバルが有効なら、自動で再発行。固定期限(スライド延長ではない。推測)。
- PIN を出さない条件: OTP を IdP に追加しない。IdP を1つにして「Apply instant authentication」を有効にすると、ログイン画面を飛ばして直接 IdP へ。GitHub と Google の両方を有効にすると、選択画面(ボタン1回)。IdP 側のセッションの長さは未確認。
- Safari の ITP: サーバーがファーストパーティで設定した Cookie(`CF_Authorization`)には、7日の上限が適用されない、という WebKit 担当者の発言(2022年・古い)。現行版での再確認は未確認。
- **PWA(ホーム画面)**: Safari と別の Cookie ストレージを持つ、という報告が多い(公式の明文なし・未確認)。PWA 内で、別に初回ログインが要る可能性。外部ドメインへ移って戻ったとき、Cookie が残るかは、実機で検証。
- 取り消し: ポリシーからメールを外しても、発行済みトークン(最大1か月)は有効。ユーザーの Revoke が要る。IdP のアカウントが有効なら、再ログインできてしまう → **Worker 側でも、メールの許可リスト(環境変数)を照合**して、即時に取り消せるようにする。

## 4. SSE・ストリーミング
- Workers の HTTP 処理に、壁時計時間の上限はない(接続している間)。ランタイム更新時に、最大20分の猶予で切られることがある。
- 無通信が約100秒続くと切れた、という報告(公式の記述なし・未確認)。**15〜30秒ごとに `: ping` の SSE コメントを送る**。
- 同じオリジン上の fetch POST と EventSource には、`CF_Authorization` Cookie が自動で付く(CORS は不要)。期限切れ後のリクエストは、チームドメインへ302され、fetch では CORS エラーに見える → 401/403/リダイレクト/ネットワークエラー時に、`location.reload()` で再認証させる。未送信の入力は保存する。
- 接続中の SSE が、トークンの期限切れで切られるかは未確認(切られないと推測)。Cookie の SameSite は Lax(Strict はループの恐れ)。

## 5. 料金・上限
- Zero Trust Free: **50ユーザー、$0 forever**。ログの保持は24時間。シートは「認証イベント」で消費され、手動で削除するまで残る(自動失効は1か月〜1年で設定可)。上限に達すると、新しいユーザーがログインできない。
- 未確認: ポリシーで拒否された他人が、GitHub でログインを試したときに、**シートを消費するか**(消費するなら、50席を埋められる恐れ)。申し込み時に支払い方法の登録が要るか。
- Workers Free: 1日10万リクエスト、CPU 1回10ms。DO も Free で使える(SQLite バックエンドのみ)。Access で拒否されたリクエストは、Worker を起動しない(推測)。

## 6. 設定の手順(推奨)
1. Zero Trust を有効にし、Free プランとチーム名を決める。
2. GitHub(OAuth App: Homepage `https://<team>.cloudflareaccess.com`、Callback `.../cdn-cgi/access/callback`)と/または Google(OAuth同意画面は、本番公開が要る。未確認)を IdP に追加。**OTP は追加しない**。
3. グローバルセッションを1か月に。
4. wrangler 設定: `workers_dev: false`、`preview_urls: false`、カスタムドメインの routes。
5. Worker の Access タブで「Protect this Worker」→「All traffic」。ポリシーは、許可するメールのリスト。アプリのセッションは1か月。
6. ログイン方法を絞る(IdP が1つなら Instant auth)。Cookie は HttpOnly、SameSite は Lax。
7. AUD タグと、チームドメインを、環境変数に。
8. Worker の入口で、`ctx.access` か JWT を検証。失敗は403。Worker 側のメール許可リストも照合。
9. 検証済みのメールで DO を選ぶ。
10. SSE は15〜30秒ごとに ping。フロントは、401/403・リダイレクト・ネットワークエラーで再認証。
11. 確認: 旧 workers.dev と Version URL が 404 か Access になる。未ログインの curl が 302/403。偽の `Cf-Access-Jwt-Assertion` が 403。

## 実装前に検証すべき上位5項目
1. Python Workers から `ctx.access.getIdentity()` が呼べるか。Static Assets と併用したとき、`Cf-Access-Jwt-Assertion` が Worker に届くか。
2. iPhone のホーム画面 PWA で、GitHub/Google のログインが完了し、数週間後も保たれるか(Safari 単体も)。
3. Worker 単位の Access と `workers_dev`/`preview_urls` = false で、Access を通らない URL が1つも残らないか。
4. SSE の無通信タイムアウトの実際の値。期限切れ前後での、SSE と POST の振る舞い。
5. 拒否された第三者のログインが、シートを消費するか。支払い方法の登録が要るか。

## 設計への影響(私のメモ)
- 静的ファイル(HTML/JS)を Worker の Static Assets で配信すると `ctx.access` が使えないので、**JWT を自分で検証する**前提にするのが安全。
- 通信は **SSE(WebSocket ではなく)** にする方針は、この調査でも支持される。
