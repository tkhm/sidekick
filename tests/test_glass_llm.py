"""グラス用の基準の検査(費用なし。Claude の応答は偽物)。カードの中身の良し悪しは、experiments/eval_glass_cards.py で見る。

実行: uv run python tests/test_glass_llm.py
"""
import asyncio
import json
from types import SimpleNamespace as NS

from sidekick import glass_llm
from sidekick.glass_llm import (
    CARD_LIMIT, GLASS_RESEARCH_PROMPT, GLASS_TRIAGE_PROMPT, GlassLLM, RoutedLLM, glass_uid, parse_glass_research, with_glass,
)
from sidekick.llm import RESEARCH_PROMPT, TRIAGE_PROMPT, AnthropicLLM, MockLLM
from sidekick.session import Session, SessionConfig, Utterance


class FakeStream:
    def __init__(self, text):
        self.text = text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        pass

    def __aiter__(self):
        async def none():
            for x in ():
                yield x
        return none()

    async def get_final_message(self):
        usage = NS(input_tokens=1, output_tokens=1, server_tool_use=NS(web_search_requests=1))
        return NS(usage=usage, stop_reason="end_turn", content=[NS(type="text", text=self.text)])


def fake_llm(triage: dict, research: dict):
    """本物の AnthropicLLM の通信だけを偽物にする。seen に、使われたプロンプトを残す。"""
    llm, seen = AnthropicLLM("m", api_key="x"), []

    async def create(**k):
        seen.append(k["system"])
        return NS(usage=NS(input_tokens=1, output_tokens=1), content=[NS(type="text", text=json.dumps(triage))])

    def stream(**k):
        seen.append(k["system"])
        return FakeStream(json.dumps(research))

    llm.client = NS(messages=NS(create=create, stream=stream))
    return llm, seen


def card(kind="link", url="https://a.example", title="t", summary="s"):
    return {"kind": kind, "title": title, "summary": summary, "url": url, "confidence": "high"}


def parse(*cards):
    return parse_glass_research(json.dumps({"cards": list(cards)})).cards


def test_cards_are_limited_in_code():
    urls = [f"https://{c}.example" for c in "abcde"]
    got = parse(card("surprise", urls[0]), card("surprise", urls[1]), card("answer", urls[2]), card("option", urls[3]), card("recent", urls[4]))
    assert [c.kind for c in got] == ["answer", "surprise", "option"]  # 答えが先頭、同じ観点は1枚、合わせて3枚
    assert [c.kind for c in parse(card("option"), card("answer"))] == ["answer"]  # 同じ出典なら、答えのほうを残す
    assert parse({**card(), "url": None}) == [] and parse(card("謎"))[0].kind == "link"


def test_body_is_never_cut_mid_sentence():
    title, first = "見" * 15, "あ" * 40 + "。"
    fits = first + "い" * (CARD_LIMIT - 15 - 42) + "。"
    assert parse(card(title=title, summary=fits))[0].summary == fits
    assert parse(card(title=title + "出", summary=fits))[0].summary == first  # 見出しが長ければ、本文を短くする
    assert parse(card(summary="う" * (CARD_LIMIT + 10)))[0].summary == "う" * (CARD_LIMIT + 10)  # 区切りがなければ、そのまま


def test_triage_one_query_and_topic_gap():
    llm = GlassLLM(AnthropicLLM("m", api_key="x"))

    def queries(reason):
        return llm._parse_triage(json.dumps({"topic": "t", "reason": reason, "queries": [{"q": "a", "want": "w"}, {"q": "b"}]})).queries

    assert queries("topic") == ["a"] and queries("topic") == []  # 話題から広げる検索は、間隔を空ける
    assert queries("need") == ["a"]  # 質問や迷いは、待たせない
    assert queries("none") == []
    llm._last_topic -= glass_llm.TOPIC_GAP_SEC
    assert queries("topic") == ["a"]


def test_source_decides_the_prompt():
    """同じ会話を共有していても、Web 版の発話には Web 版のプロンプト、グラスの発話にはグラス用のプロンプトを使う。"""
    async def go():
        web, seen = fake_llm({"reason": "need", "queries": [{"q": "金継ぎ 簡易", "want": "w"}]}, {"cards": [card("answer")]})
        llm = with_glass(web)
        assert isinstance(llm, RoutedLLM) and llm.name == web.name
        s = Session(llm, config=SessionConfig(debounce_sec=0.01, min_gap_sec=0.0, min_update_gap_sec=0.0))
        s.add_turn(Utterance(text="Web の画面から来た発話", uid="w1"))
        await asyncio.sleep(0.1)
        assert seen == [TRIAGE_PROMPT, RESEARCH_PROMPT] and "kind" not in s.cards[0]
        s.reset(), seen.clear()
        s.add_turn(Utterance(text="グラスから来た発話", uid=glass_uid(None)))
        await asyncio.sleep(0.1)
        assert seen == [GLASS_TRIAGE_PROMPT, GLASS_RESEARCH_PROMPT] and s.cards[0]["kind"] == "answer"
    asyncio.run(go())


def test_mock_is_untouched():
    m = MockLLM()
    assert with_glass(m) is m


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
