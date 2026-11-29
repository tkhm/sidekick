"""検索語の重複判定。連発は抑え、新しく聞こえた手がかりを使う補足の検索は通す(連発の抑制と、手がかりの補足の両立)。"""
from sidekick.dedupe import dedupe_queries

FIRST = "ホシミモール 隣 建物"
HEARD = "ミなもとかルーマとかそういう感じだったと思うんだけど"


def passes(q, searched, recent, fresh=""):
    return bool(dedupe_queries([q], searched, recent, fresh)[0])


def test_clue_from_new_utterance_passes_within_window():
    for q in ["ホシミモール 隣 建物 日本 ミナモ ルーマ", "ホシミモール 隣 ミナ ルーマ", "ホシミモール 隣 建物 ミナモ ルマー 日本"]:
        assert passes(q, [FIRST], [FIRST], HEARD), q  # ミナモ/ルーマ のどちらかが、聞こえた発話にある(表記ゆれは同じ語)


def test_clue_with_single_new_token_passes():
    assert passes("ホシミモール 隣 建物 ミナモ", [FIRST], [FIRST], HEARD)  # 含む関係でも、新しい手がかりなら通す


def test_burst_of_variations_still_dropped():
    # LLM が一般的な語を足しただけ(発話に出てこない)。従来どおり弾く
    for q in ["ホシミモール 隣 建物 店舗", "ホシミモール 隣 建物 施設 一覧", "ホシミモール 隣 建物"]:
        assert not passes(q, [FIRST], [FIRST], HEARD), q
    assert not passes("ホシミモール 隣 建物 ミナモ", [FIRST], [FIRST], "")  # 新しい発話が無ければ、従来どおり


def test_generic_words_do_not_count_as_clues():
    # 同じ商品の別の側面(効果・肩こり)。聞こえた発話にあっても、一般的な語なので、連発は抑える(以前の再生では、一般語まで広げると検索が14回に増えた)
    first = "ミドリ酵素 サプリ"
    assert not passes("ミドリ酵素 サプリ 効果 肩こり", [first], [first], "効果があるのか肩こりが変わるのか")


def test_word_already_searched_is_not_new():
    assert not passes("ホシミモール 隣 建物 ミナモ", [FIRST, "ミナモ ルマー"], [FIRST, "ミナモ ルマー"], HEARD)


def test_dup_inside_same_batch_dropped():
    keep, dropped = dedupe_queries(["ミナモ ルーマ 港北", "ミナモ ルーマ 港北"], [], [], HEARD)
    assert len(keep) == 1 and len(dropped) == 1


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("ok", n)
