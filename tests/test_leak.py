"""厳格モードで、会話の中身が、トレース・指標・ログ・保存に漏れないことの検査(費用なし。モックのLLM)。

実行: uv run --with pytest pytest tests -q    (または  uv run python tests/test_leak.py)
"""
import asyncio
import contextlib
import io
import json

from sidekick.llm import LLMError, MockLLM
from sidekick.metrics import MemoryMetrics
from sidekick.session import Session, SessionConfig, Utterance

SECRET = "ZQXSECRETZQX"
TEXTS = [f"昨日{SECRET}という名前のお店に行ってきたんだけど本当においしかった", f"{SECRET}って何のお店だっけ？"]
CFG = SessionConfig(debounce_sec=0.01, min_gap_sec=0.0, min_update_gap_sec=0.0)


async def _drive(llm, privacy):
    m = MemoryMetrics()
    s = Session(llm, privacy=privacy, metrics=m, config=CFG)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        for i, t in enumerate(TEXTS):
            s.add_turn(Utterance(text=t, speaker="other", uid=f"u{i}"))
            await asyncio.sleep(0.5)
        await asyncio.sleep(0.5)
    return s, m, out.getvalue()


def _assert_clean(s, m, log):
    blob = json.dumps({"trace": s.trace, "metrics": m.events}, ensure_ascii=False) + log
    assert SECRET not in blob, "会話の中身が、記録・指標・ログに漏れている"


def test_strict_no_leak_normal():
    s, m, log = asyncio.run(_drive(MockLLM(), "strict"))
    _assert_clean(s, m, log)
    assert m.events, "指標が記録されていない"
    assert any(e["type"] == "run" for e in m.events)


def test_strict_no_leak_on_errors():
    class Boom(MockLLM):
        async def triage(self, *a, **k):
            raise LLMError("parse", "出力のJSONを解析できません", detail=SECRET)

    s, m, log = asyncio.run(_drive(Boom(), "strict"))
    _assert_clean(s, m, log)
    assert any(e.get("error_code") == "parse" for e in m.events)

    class Raw(MockLLM):
        async def triage(self, *a, **k):
            raise RuntimeError(SECRET)

    s, m, log = asyncio.run(_drive(Raw(), "strict"))
    _assert_clean(s, m, log)


def test_full_mode_keeps_content_locally():
    s, m, _ = asyncio.run(_drive(MockLLM(), "full"))
    assert SECRET in json.dumps(s.trace, ensure_ascii=False)  # 手元の調査用には、残る
    assert SECRET not in json.dumps(m.events, ensure_ascii=False)  # 指標には、full でも、中身を入れない


def test_close_discards_content():
    s, _, _ = asyncio.run(_drive(MockLLM(), "strict"))
    s.close()
    assert s.trace == [] and s.turns == [] and s.cards == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
