"""設計文書とリポジトリのずれを見つける。標準ライブラリだけで動く: python3 tests/test_docs.py"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = subprocess.check_output(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, text=True).splitlines()
FILES = [f for f in FILES if (ROOT / f).is_file()]
TEXT = {f: (ROOT / f).read_text(encoding="utf-8") for f in FILES
        if f.endswith((".md", ".py", ".js", ".mjs", ".jsonc")) and "spikes/" not in f}
MD = {f: t for f, t in TEXT.items() if f.endswith(".md")}
DESIGN = {f: MD[f] for f in ("docs/architecture.md", "docs/glass/architecture.md", "docs/glass/development.md")}
CODE = "\n".join(t for f, t in TEXT.items() if not f.endswith(".md") and f != "tests/test_docs.py")

# 設計仕様の ID、値を決めているファイル、定数名、文書での書き方
SPECS = [
    ("01-1", "glass/common/utterance.js", "PROVISIONAL_FIRST_CHARS", lambda v: f"{v:g}字たまったら"),
    ("01-1", "glass/common/utterance.js", "PROVISIONAL_GROWTH_CHARS", lambda v: f"{v:g}字増え"),
    ("01-1", "glass/common/utterance.js", "PROVISIONAL_MIN_GAP_MS", lambda v: f"{v / 1000:g}秒以上"),
    ("01-2", "glass/common/utterance.js", "MAX_UTTERANCE_CHARS", lambda v: f"{v:g}字になったら"),
    ("02-2", "src/sidekick/glass.py", "KEY_EXPIRES_SEC", lambda v: f"{v:g}秒以内"),
    ("02-2", "src/sidekick/glass.py", "KEY_SESSION_SEC", lambda v: f"最長{v / 3600:g}時間" if v >= 3600 else f"最長{v / 60:g}分"),
    ("02-3", "src/sidekick/glass.py", "DEFAULT_KEYS_PER_HOUR", lambda v: f"{v:g}回まで"),
    ("03-1", "src/sidekick/glass_app.py", "PING_SEC", lambda v: f"{v:g}秒ごと"),
    ("03-1", "glass/common/api.js", "SILENCE_MS", lambda v: f"{v / 1000:g}秒何も"),
    ("04-1", "glass/common/layout.js", "MAX_CARDS", lambda v: f"{v:g}件まで"),
    ("04-3", "src/sidekick/glass_llm.py", "MAX_TITLE", lambda v: f"見出しは{v:g}字"),
    ("04-3", "src/sidekick/glass_llm.py", "BODY_TARGET", lambda v: f"本文は{v:g}字"),
    ("04-3", "src/sidekick/glass_llm.py", "CARD_LIMIT", lambda v: f"合計が{v:g}字"),
    ("05-2", "src/sidekick/glass_llm.py", "TOPIC_GAP_SEC", lambda v: f"{v:g}秒以上"),
    ("05-3", "src/sidekick/glass_llm.py", "MAX_CARDS_PER_RUN", lambda v: f"{v:g}件まで"),
    ("06-1", "src/sidekick/glass.py", "MIN_TOKEN_CHARS", lambda v: f"{v:g}文字以上"),
    ("06-6", "src/sidekick/accounts.py", "INVITE_TRIES", lambda v: f"{v:g}回まちがえると"),
    ("06-7", "src/sidekick/accounts.py", "CODE_LEN", lambda v: f"コードは{v:g}文字"),
    ("06-7", "src/sidekick/accounts.py", "PAIR_SEC", lambda v: f"{v / 60:g}分で切れ"),
    ("08-4", "src/sidekick/accounts.py", "NEAR", lambda v: f"上限の{v * 10:g}割"),
]


def report(errors):
    assert not errors, "\n  " + "\n  ".join(errors)


def test_links():
    bad = []
    for f, t in MD.items():
        for link in re.findall(r"\]\(([^)\s]+)\)", t):
            path = link.split("#")[0]
            if path and "://" not in path and not ((ROOT / f).parent / path).exists():
                bad.append(f"{f}: リンク先がない {link}")
    report(bad)


def test_images_are_used():
    used = "\n".join(DESIGN.values())
    report([f"{f}: どの文書からも使われていない" for f in FILES
            if f.startswith("docs/images/") and Path(f).name not in used])


def test_files_exist():
    bad = []
    for f, t in DESIGN.items():
        for name in re.findall(r"`((?:[\w.-]+/)*[\w-]+\.(?:py|js|mjs|md|html))`", t):
            ok = any(x == name or x.endswith("/" + name) for x in FILES)
            if not ok:
                bad.append(f"{f}: ファイルがない {name}")
    report(bad)


def test_env_names_exist():
    known = CODE + (ROOT / ".env.example").read_text(encoding="utf-8")
    bad = []
    for f, t in DESIGN.items():
        for name in set(re.findall(r"`([A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+)(?:=[^`]*)?`", t)):
            if name not in known and name != "VOICE_RECOGNITION":  # Android の音源の名前
                bad.append(f"{f}: コードにない設定 {name}")
    report(bad)


def test_ids_are_defined():
    design = "\n".join(DESIGN.values())
    defined = set(re.findall(r"^#{3,4} ((?:ADR|DS)-G?\d+)", design, re.M))
    defined |= set(re.findall(r"^\| ((?:ASR|UC|ADR)-G?\d+|[REC]\d) \|", design, re.M))
    headings = set(re.findall(r"^#### (ADR-G?\d+)", design, re.M))
    index = set(re.findall(r"^\| (ADR-G?\d+) \|", design, re.M))
    bad = [f"ADR の索引と本文がそろっていない {i}" for i in sorted(headings ^ index)]
    for f, t in TEXT.items():
        if f == "tests/test_docs.py":
            continue
        for i in sorted(set(re.findall(r"\b(?:ADR|ASR|UC|DS)-G?\d+", t)) - defined):
            bad.append(f"{f}: 定義のない ID {i}")
    report(bad)


def test_spec_values_match_code():
    doc, bad = DESIGN["docs/glass/development.md"], []
    for spec, path, const, words in SPECS:
        row = re.search(rf"^\| {spec} \|.*$", doc, re.M)
        value = re.search(rf"^(?:export )?(?:const )?{const} = ([\d.]+)", TEXT[path], re.M)
        if not row or not value:
            bad.append(f"{spec}: 設計仕様か {path} の {const} が見つからない")
        elif words(float(value[1])) not in row[0]:
            bad.append(f"{spec}: {path} の {const} は {value[1]}。文書に「{words(float(value[1]))}」がない")
    report(bad)


if __name__ == "__main__":
    failed = 0
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            try:
                f(); print("ok", n)
            except AssertionError as e:
                failed += 1; print("NG", n, e)
    raise SystemExit(1 if failed else 0)
