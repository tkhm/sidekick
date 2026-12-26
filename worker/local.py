"""Worker 版を、手元で招待制として動かす。公開もデプロイもしない。

リポジトリの .env のキーを使い、共通ロジックのコピー、必要なら npm install、起動までを続けて行う。
自分の wrangler.local.jsonc と .dev.vars は読まず、書き換えもしない。登録と使用量は worker/.wrangler/state に残る。
使い方: uv run python worker/local.py [--stt-key-sec 60]
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT = 8788
ADMIN = "dev@example.com"  # 手元では Access の代わりに、この人としてログインした扱いになる


def read_env(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        key, sep, value = line.partition("=")
        if sep and not key.lstrip().startswith("#"):
            out[key.strip().removeprefix("export ").strip()] = value.strip().strip("\"'")
    return out


def prepare() -> None:
    """共通ロジックをコピーし、必要なら npm の部品を入れる。"""
    subprocess.run([sys.executable, HERE / "sync_core.py"], check=True)
    lock, done = HERE / "package-lock.json", HERE / "node_modules/.package-lock.json"
    if not done.exists() or done.stat().st_mtime < lock.stat().st_mtime:
        subprocess.run(["npm", "ci"], cwd=HERE, check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Worker 版を、手元で招待制として動かす")
    ap.add_argument("--stt-key-sec", type=int, default=600, help="音声認識の一時キー1本で聞き取れる秒数。切り替えを短い時間で確かめるときに縮める(既定600)")
    opt = ap.parse_args()
    if not 10 <= opt.stt_key_sec <= 600:
        ap.error("--stt-key-sec は 10〜600")

    env = read_env(HERE.parent / ".env") | os.environ
    keys = {k: env.get(k, "") for k in ("ANTHROPIC_API_KEY", "SONIOX_API_KEY")}
    if not keys["ANTHROPIC_API_KEY"]:
        sys.exit(".env に ANTHROPIC_API_KEY がない。Worker 版にはモックがないので、カードが出ない")
    if not keys["SONIOX_API_KEY"]:
        print("注意: .env に SONIOX_API_KEY がない。文字で送ることはできるが、聞き取りはできない")

    prepare()

    settings = keys | {"DEV_USER": ADMIN, "ADMIN_EMAIL": ADMIN, "GLASS_INVITE": "1", "STT_KEY_SEC": str(opt.stt_key_sec)}
    env_file = HERE / ".wrangler" / "local.env"  # .wrangler/ は Git の管理外
    env_file.parent.mkdir(exist_ok=True)
    env_file.touch(mode=0o600)
    env_file.write_text("".join(f'{k}="{v}"\n' for k, v in settings.items()), encoding="utf-8")

    print(f"""
  サーバー     本物のコード  この機器の中の Worker(Cloudflare には出さない)
  音声認識     本物          Soniox。1本のキーで {opt.stt_key_sec} 秒まで
  調べる処理   本物          Claude
  ログイン     省略          Cloudflare Access の代わりに、いつも管理者として扱う

  管理画面            http://localhost:{PORT}/admin
  ブラウザの確認画面  http://localhost:{PORT}/glass/check/
""", flush=True)
    cmd = ["uvx", "--from", "workers-py", "pywrangler", "dev", "--port", str(PORT), "--env-file", str(env_file)]
    try:
        sys.exit(subprocess.run(cmd, cwd=HERE, env=os.environ | {"WRANGLER_SEND_METRICS": "false"}).returncode)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
