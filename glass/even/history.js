// 出たカードの記録。あとで出典つきで見返すために、スマホの中にだけ保存する。画面には依存しない。
const KEEP_MS = 7 * 24 * 3600 * 1000;
const GAP_MS = 30 * 60 * 1000; // カードがこれだけ途切れたら、別の会話とみなす
const MAX_CARDS = 200; // 保存先に入る量が公式文書にないので、控えめにする

/**
 * load() と save(文字列) は保存先。onChange(会話の一覧) は、内容が変わるたびに呼ぶ。
 * 一覧は新しい順で、{ at, cards: [{ id, title, summary, url, low, at }] }。
 */
export function createHistory({ load, save, onChange, onSaveError, now = Date.now }) {
  let talks = [], split = false, showing = [], erased = [];
  let saving = Promise.resolve();

  function changed() {
    onChange?.(talks);
    const text = JSON.stringify({ talks, erased });
    saving = saving.then(() => save(text)).then((ok) => { if (ok === false) throw new Error(); }).catch(() => onSaveError?.());
    return saving;
  }

  /** 古いカードと、多すぎるカードを捨てる。捨てたら true。 */
  function prune() {
    const count = () => talks.reduce((n, t) => n + t.cards.length, 0);
    const before = count(), oldest = now() - KEEP_MS;
    let room = MAX_CARDS;
    talks = talks
      .map((t) => ({ ...t, cards: t.cards.filter((c) => c.at > oldest && room-- > 0) }))
      .filter((t) => t.cards.length);
    return count() !== before;
  }

  return {
    async open() {
      try {
        const saved = JSON.parse((await load()) || "{}");
        talks = saved.talks ?? [];
        erased = saved.erased ?? [];
      } catch { /* 読めなければ、空から始める */ }
      prune() ? await changed() : onChange?.(talks);
    },

    /** いまグラスに出ているカード(新しい順)を渡す。同じカードが何度届いても、1件にする。 */
    add(cards) {
      showing = cards.map((c) => c.id);
      const known = new Set([...erased, ...talks.flatMap((t) => t.cards.map((c) => c.id))]);
      const fresh = cards.filter((c) => !known.has(c.id));
      if (!fresh.length) return;
      const at = now(), last = talks[0];
      if (split || !last || at - last.cards[0].at > GAP_MS) talks.unshift({ at, cards: [] });
      split = false;
      talks[0].cards.unshift(...fresh.map((c) => ({ id: c.id, title: c.title, summary: c.summary, url: c.url, low: c.confidence === "low", at })));
      prune();
      changed();
    },

    /** 次のカードから、別の会話にする。 */
    newTalk() { split = true; },

    /** すべて消す。グラスに出たままのカードは、また届いても記録しない。 */
    clear() {
      talks = [];
      erased = showing;
      return changed();
    },
  };
}
