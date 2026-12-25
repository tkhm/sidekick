"""LLM の呼び出しの前に上限を確かめ、あとで使った量を数える。"""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from .llm import LLM, Analysis, LLMError, Triage

MESSAGES = {
    "quota_user": "今月の上限です。翌月1日に戻ります",
    "quota_total": "全体の上限です。翌月1日に戻ります",
    "stopped": "利用が止められています",
}


class MeteredLLM:
    """`quota()` は {"ok", "code"}、`record(**使用量)` は使った量の記録。どちらかが失敗したら、費用を数えられないので使わせない。"""

    def __init__(self, llm: LLM, quota: Callable[[], Awaitable[dict]], record: Callable[..., Awaitable[None]]) -> None:
        self.llm, self.quota, self.record, self.name = llm, quota, record, llm.name

    async def _check(self) -> None:
        q = await self.quota()
        if not q["ok"]:
            raise LLMError("limit", MESSAGES.get(q["code"], "利用できません"))

    async def _count(self, usage: dict) -> None:
        await self.record(searches=usage.get("searches", 0), tokens_in=usage.get("in", 0), tokens_out=usage.get("out", 0))

    async def triage(self, *a, **k) -> Triage:
        await self._check()
        t = await self.llm.triage(*a, **k)
        await self._count(t.usage)
        return t

    async def research(self, turns, card_titles, queries, *a, **k) -> Analysis:
        await self._check()
        try:
            r = await self.llm.research(turns, card_titles, queries, *a, **k)
        except (LLMError, asyncio.CancelledError):  # 会話を消したときも、ここで止まる
            await self._count({"searches": len(queries)})  # 途中で終わると、実際の回数が分からない。検索したものとして数える
            raise
        await self._count(r.usage)
        return r
