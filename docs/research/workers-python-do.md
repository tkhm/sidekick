# 調査: Python Workers + Durable Objects で、このアプリを動かせるか

調査日: 2026-11-29(サブエージェントによる調査。ドキュメントとソース(workers-py、workerd)の読解。「確認済み」は、ドキュメントやソースで裏が取れたという意味で、**実機ではまだ一度も動かしていない**)。

## 結論
- 技術的には、**成立する見込みが高い**。ただし、無料枠で動くかは未確定。**最大の不確定要素は、無料プランの CPU 時間(1リクエストあたり 10ms)**。有料プラン(月5ドル)なら、主要な部品は一次情報で裏が取れた。
- Python Workers は 2026-09-21 に GA。compat date が 2026-09-08 以降なら、既定で Python 3.14。

## 1. Python Workers の制約
- **anthropic SDK**: 動く見込み(推測寄り。単体での動作報告は見つからず)。最新の anthropic 2.14.0 は httpx ではなく **httpx2** に依存。httpx2 は Emscripten 環境で JS の fetch を使い、**応答本体を `getReader()` で少しずつ読む(本当にストリーミング)**(ソースで確認)。jiter・pydantic_core には、cp314 の pyemscripten wheel がある(確認済み)。GA の記事に、同じ構成の openai SDK が動くとの記述。`AsyncAnthropic` を使う(**このアプリは、すでに AsyncAnthropic を使用**。pyproject は `anthropic>=2.14.0`)。バージョンは固定する。
  - 代替: `from workers import fetch` で REST を直接呼ぶ(`async for chunk in resp.body`。SSE の行は自前でパース)。
  - 注意: httpx2 は、Emscripten 上で timeout 以外の transport オプション(verify・limits・proxy・retries)を、警告のうえ無視する。
- **FastAPI**: 動く(確認済み)。`from workers import asgi; Default = asgi.entrypoint(app)`。ASGI アダプタは、`more_body=True` のとき TransformStream で、StreamingResponse/SSE も流せる。**ただし、リクエストのたびに lifespan の startup が走る** → CPU 節約のため、FastAPI を使わない薄いルーティングも検討。
- **バックグラウンド処理**: 通常の Worker では、応答後のタスクは30秒まで。**DO なら、応答ストリームや外部 fetch が進行中である限り生きている**。2026-10-01 以降の compat date では、保留中の I/O が、DO の退避を操作ごとに最大15分防ぐ。→ **解析は、DO の中で `asyncio.create_task` で走らせる**。
- **urllib/ソケット**: urllib は標準ライブラリの除外一覧には入っていないが、外向きHTTPは fetch 前提 → `images.py`(og:image 取得)は、`workers.fetch` か httpx2 の AsyncClient に置き換える。`html.parser` はそのまま使えるはず。threading/multiprocessing は import だけできて機能しない(このアプリは使っていない)。
- **制限(2026-11-25 時点)**: 無料: CPU **10ms**/リクエスト、メモリ128MB、subrequest 50/リクエスト、10万リクエスト/日。有料: CPU 既定30秒(最大5分)、subrequest 1万。HTTP の壁時計時間は、接続している間は上限なし。CPU 時間に I/O の待ちは含まない。ランタイム更新時に、ストリームへ最大20分の猶予後に切断。**コールドスタート 平均約1.0秒**(fastapi・httpx・pydantic。2025-12 の記事)。

## 2. Durable Objects(Python)
- 書き方: `from workers import DurableObject` を継承。Worker から `self.env.SESSION.getByName(user_id)` でスタブを取り、RPC か `stub.fetch()`。設定は新しい `exports` ブロック。
- **SSE を DO から流し続けられる見込みが高い**: workerd のソースに「actor(DO)では IoContext は actor ごとに1つ」とあり、`GET /events` で作ったストリームの writer に、`POST /utterance` から起動したタスクが書き込める見込み(通常の Worker なら "Cannot perform I/O on behalf of a different request" になるパターン)。ストリーム応答が進行中の間、DO はメモリに常駐。接続も I/O もなくなると、70〜140秒後に退避され、メモリ状態は消える(会話は一時的なので許容)。再起動時は、EventSource の自動再接続を前提に。
- **課金**: 無料枠は、リクエスト10万/日、**13,000 GB-s/日**、SQLite ストレージ5GB。メモリは常に128MBで計算。**概算(5名が各30分、接続中は常に課金)**: 9,000秒 × 0.128GB = 約1,152 GB-s/日 → 無料枠の約9%。
- **DO の CPU 上限**: 表は30秒だが、FAQ には「Worker と同じプラン別の上限」ともある。無料で10msと30秒のどちらが適用されるか、**未確認**。
- SSE と WebSocket(hibernation): この規模なら、SSE が単純で適している。15〜30秒ごとに `: ping` を送る。

## 3. 開発と配備
- 必要: **uv と Node(npm)の両方**。`uvx --from workers-py pywrangler init`、`uv run pywrangler dev`、`uv run pywrangler deploy`。シークレットは `uv run pywrangler secret put ANTHROPIC_API_KEY`(推測)。依存は `pyproject.toml` から `python_modules/` に束ねられる。
- ローカル実行は workerd(約123MB)。**この Pi(arm64)で動くかは未確認**。→ 開発・配備は、**Mac で行う想定**。
- 静的ファイル: Static Assets(ファイルに一致するリクエストは Worker を通らず、無料・無制限)。`/api/*` などの一致しないパスだけ Worker へ。**ただし、Static Assets を使うと、Access の `ctx.access` が渡らない(cloudflare-access.md)ので、JWT を自前で検証する**。
- 設定ファイルの最小例:
```jsonc
{
  "name": "sidekick", "main": "src/entry.py",
  "compatibility_date": "2026-11-28", "compatibility_flags": ["python_workers"],
  "assets": { "directory": "./public", "binding": "ASSETS" },
  "durable_objects": { "bindings": [{ "name": "SESSION", "class_name": "Session" }] },
  "exports": { "Session": { "type": "durable-object", "storage": "sqlite" } },
  "routes": [{ "pattern": "sidekick.example.com", "custom_domain": true }]
}
```
(会話の中身を残さないため、`observability` の無効化も必要。metrics-privacy.md 参照。)

## 4. 落とし穴
- 無料の **CPU 10ms**: Python/pydantic のイベント処理や FastAPI の lifespan が超えると、エラー1102。
- 無料の **subrequest 50/リクエスト**: DO の中の subrequest は、「最新の未完了リクエスト」に計上される(workerd のコメント)。長く開いた SSE の GET に、og:image 取得などが溜まって50件を超えないかが不明(推測のリスク)。
- anthropic 2.x が httpx2 系。バージョン固定。
- 切断の検知: writer への write が例外を投げたら、接続を外す。DO の再起動で、状態は消える。

## 最小スパイクの手順(1〜2時間)
1. `uvx --from workers-py pywrangler init spike`、dependencies に `anthropic==2.14.0`。
2. `src/entry.py`(約60行): Worker が `/api/*` を `getByName(u)` の DO に渡す。DO の `/events` は `js.TransformStream.new()` の writer を保持し、`text/event-stream` で返す。`/utterance` は `asyncio.create_task(analyze())` を起動して 202。`analyze()` は `AsyncAnthropic().messages.stream(...)`(web_search)で、各イベントの時刻を SSE に書き、`workers.fetch` で og:image を1件取得。
3. `.dev.vars` に API キー、`uv run pywrangler dev`。`curl -N .../api/events?u=a` と `curl -X POST .../api/utterance` を同時に実行し、イベントが少しずつ届くことを確認。
4. 無料アカウントに deploy し、同じ手順。`pywrangler tail` と Workers Logs で cpuTime と outcome(`exceededCpu` の有無)を確認。SSE を30分開いたままにする。
5. ダッシュボードで、DO の duration(GB-s)と subrequest 数を確認。

## 実装前に、最優先で検証すべき5項目
1. 無料プランで、Worker と DO の両方が **CPU 10ms** に収まるか。DO の CPU 上限が、10msと30秒のどちらか。
2. anthropic 2.x(httpx2)の `AsyncAnthropic` と、web_search を使うストリーミングが、本番環境でイベントを少しずつ受け取れるか。
3. DO の中で、別リクエストから起動したタスクが SSE の writer に書き込めるか。30分接続を続けられるか。切断を検知できるか。
4. 無料プランの subrequest 50件の数え方。長い SSE に計上が溜まらないか。
5. Raspberry Pi(arm64)で `pywrangler dev` と workerd が動くか(動かなければ、Mac で行う)。

## 動かない場合の代替
| 案 | 費用 | 移植量 | 要点 |
|---|---|---|---|
| A. Python Workers の有料プラン | 月5ドル | 小 | CPU 上限の問題がほぼ消える |
| B. TypeScript に移植(Workers + DO) | 無料の可能性が高い | 中(約450行を書き直し) | JS は CPU 効率が高い。JS SDK の Workers 対応は未確認 |
| C. Cloudflare Containers(FastAPI のまま) | 月5ドルに含まれる分+従量 | 最小 | 無料プランは対象外。起動に数秒 |
| D. 他社のスケールゼロ(Cloud Run など) | ほぼ無料〜 | 最小 | 応答後のバックグラウンド CPU の扱いに注意(未調査) |

## 実機(Pi 上の workerd)での検証結果(2026-11-29, spikes/workers-spike)
- **Pi(arm64)で `pywrangler dev` と workerd が動く**。Cloudflare へのログインは不要。初回起動は依存の取得で数十秒、`import anthropic` の初回は約11秒(ローカル。本番での CPU 計上は未測定)。
- **anthropic 2.14.0(`AsyncAnthropic`)が動く**。ただし、**Workers 上の httpx2 は、応答の塊を `memoryview` で返し、anthropic の SSE 解析(`chunk.splitlines`)が `AttributeError` で落ちる**。`SSEDecoder.aiter_bytes` に、`bytes()` へ変換する薄い包みを挟むと解決(src/entry.py の `patch_anthropic_sse`)。SDK を更新したら、再確認する。
- Durable Object の `/events` が `TransformStream` の writer を保持し、別リクエスト(`/utterance`)から起動したタスクが、そこへ書き込める。イベントは少しずつ届く(1ミリ秒〜数百ミリ秒の間隔)。
- web_search(`web_search_20250305`、`tool_choice` で強制)つきのストリーミングも、`input_json`・`citation` を含め、少しずつ届く。
- **未確認のまま**: 無料プランの CPU 10ms(ローカルの dev では強制されない。実際に deploy して測る必要)、30分の SSE、DO の GB-s、subrequest の計上。

## 本番(Cloudflare)での測定結果(2026-11-29, spikes/workers-spike を deploy)
測定は `wrangler tail --format json` の cpuTime / outcome。**このアカウントは、無料プランの CPU 10ms が適用されていない(下の `import` は CPU 5,167ms でも outcome=ok)。有料の上限で動いていたとみられ、無料プランでの可否は、この測定では分からない**。
- **トップレベルで `import anthropic` する**(デプロイ時のスナップショットに入る)。リクエスト内で取り込むと、DO の初回で CPU 5,167ms。トップレベルにすると 4ms。JS のオブジェクト(`TextEncoder` など)をトップレベルに持つと、deploy が `Can't serialize top-level variable` で失敗する(使う場所で作る)。
- 空の応答(`/ping`): CPU 10〜25ms(Worker 側。起動直後は大きい)。
- **解析 1 回(DO の `/utterance`、web_search 1 回つきのストリーミング)**: CPU **111〜201ms**、壁時計 3.7〜4.5 秒。→ **無料プランの 10ms には収まらない可能性が高い**(DO に Worker と同じ上限が適用されるなら)。有料なら、CPU の課金は 100 万 ms あたり約 0.02 ドルで、実質ゼロ。
- DO の SSE と、別リクエストから起動したタスクの書き込み、web_search つきのストリーミングは、本番でも動いた。合言葉のないリクエストは 403。例外 0。
- 未測定: 30 分の SSE(利用は 5〜10 分なので、優先度は低い)、DO の GB-s、subrequest の計上。
- 結論: **無料で収める前提は捨て、有料プラン($5/月)を前提にするのが現実的**。すでに有料なら、追加費用はない(ダッシュボードで要確認)。
