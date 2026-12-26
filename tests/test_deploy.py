"""配備の前の確認の検査(費用なし)。実行: uv run python tests/test_deploy.py"""
import copy
import sys
from pathlib import Path

WORKER = Path(__file__).resolve().parent.parent / "worker"
sys.path.insert(0, str(WORKER))
from deploy import parse, problems  # noqa: E402

sample = parse((WORKER / "wrangler.jsonc").read_text(encoding="utf-8"))
mine = copy.deepcopy(sample)
mine["vars"] |= {"ACCESS_TEAM_DOMAIN": "team", "ACCESS_AUD": "aud"}
mine |= {"workers_dev": False, "routes": [{"pattern": "sidekick.example.com", "custom_domain": True}]}

assert parse('{"a": "https://x", /* b */ "c": [1, 2,], // d\n}') == {"a": "https://x", "c": [1, 2]}
assert problems(sample, mine) == []
assert len(problems(sample, sample)) == 2  # Access の値が空
assert problems(sample, sample, first=True) == []
old = copy.deepcopy(mine)
old["migrations"].pop()
assert len(problems(sample, old)) == 1
print("ok")
