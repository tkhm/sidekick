"""共通ロジックのモジュールを、Worker のバンドルに入れる(`src/sidekick/` に、コピーを作る。生成物なので Git の管理外)。

wrangler は、`main` の隣の .py しかバンドルしない(シンボリックリンクは辿らない)ので、dev/deploy の前に必ず実行する。
FastAPI の入口(app.py)は、Worker には要らないので、コピーしない。
画面のファイルは `assets/` に集める(Web 版の画面、管理画面、登録ページ、擬似グラスの確認画面)。
使い方: uv run python worker/sync_core.py
"""
import shutil
from pathlib import Path

CORE = ["__init__.py", "access.py", "accounts.py", "dedupe.py", "glass.py", "glass_llm.py", "images.py", "llm.py", "metering.py", "metrics.py", "privacy.py", "session.py"]
src = Path(__file__).resolve().parents[1] / "src" / "sidekick"
dst = Path(__file__).resolve().parent / "src" / "sidekick"
shutil.rmtree(dst, ignore_errors=True)
dst.mkdir(parents=True)
for f in CORE:
    shutil.copy2(src / f, dst / f)
root = Path(__file__).resolve().parents[1]
assets = Path(__file__).resolve().parent / "assets"
shutil.rmtree(assets, ignore_errors=True)
shutil.copytree(src / "static", assets)
for d in ("check", "common"):
    shutil.copytree(root / "glass" / d, assets / "glass" / d)
print(f"コピー: {len(CORE)} ファイル → {dst}")
