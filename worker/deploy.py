"""Cloudflare に配備する。自分の設定(wrangler.local.jsonc)を確かめてから、共通ロジックのコピーと配備を続けて行う。

wrangler.jsonc は見本で、Access の値が空。そのまま配備すると、すべての画面が 403 になるので、このスクリプトからしか配備できないようにしてある。
使い方: uv run python worker/deploy.py [--first] [--dry-run など、wrangler deploy に渡すもの]
"""
import json
import os
import re
import subprocess
import sys

from local import HERE, prepare

LOCAL = "wrangler.local.jsonc"
# コードと一緒に変わる設定。自分の設定が古いままだと、配備に失敗するか、一部が動かない
SAME = ["main", "compatibility_date", "compatibility_flags", "observability", "assets", "durable_objects", "migrations", "analytics_engine_datasets", "ratelimits"]
ACCESS = ["ACCESS_TEAM_DOMAIN", "ACCESS_AUD"]


def parse(text: str) -> dict:
    """コメントと、末尾のカンマを許す JSON を読む。"""
    text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m[1] or "", text, flags=re.S)
    text = re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m[1] or "", text)
    return json.loads(text)


def problems(sample: dict, mine: dict, first: bool = False) -> list[str]:
    out = [f"{k} が wrangler.jsonc と違う。wrangler.jsonc の内容を写す" for k in SAME if sample.get(k) != mine.get(k)]
    if not first:
        out += [f"vars の {k} が空。Access の値を入れる" for k in ACCESS if not mine.get("vars", {}).get(k)]
    return out


def main() -> None:
    args = sys.argv[1:]
    first = "--first" in args
    args = [a for a in args if a != "--first"]
    if not (HERE / LOCAL).exists():
        sys.exit(f"worker/{LOCAL} がない。worker/wrangler.jsonc を写して、自分の値を入れる(worker/README.md)")
    sample, mine = (parse((HERE / f).read_text(encoding="utf-8")) for f in ("wrangler.jsonc", LOCAL))
    if found := problems(sample, mine, first):
        sys.exit(f"配備しない。worker/{LOCAL} を直す:\n" + "\n".join(f"  - {p}" for p in found))

    prepare()
    cmd = ["uvx", "--from", "workers-py", "pywrangler", "deploy", "-c", LOCAL, *args]
    env = os.environ | {"WRANGLER_SEND_METRICS": "false", "SIDEKICK_DEPLOY": "1"}
    sys.exit(subprocess.run(cmd, cwd=HERE, env=env).returncode)


if __name__ == "__main__":
    main()
