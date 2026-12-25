// つるの操作を、アプリの操作に変える。
//   タップ(Enter)              : 聞き取りを止める、再開する
//   スワイプ(ArrowUp / Down)   : 新しい会話にするかを確かめる。続けてタップすると、新しい会話にする
//   ダブルタップ(Backspace)    : 触らない。グラスの既定の動作(アプリの終了)のまま
const CONFIRM_MS = 4000;
const IGNORE_MS = 500; // アプリを開いたときのタップが、遅れて届くことがある

export function createControls({ onToggle, onNew, onChange, now = Date.now }) {
  let shownAt = 0, timer = 0; // null にすると、AIUI の clearTimeout がエラーになる
  const confirming = () => timer !== 0;
  const settle = () => { clearTimeout(timer); timer = 0; onChange(); };

  return {
    confirming,
    shown() { shownAt = now(); },
    reset() { if (confirming()) settle(); },
    /** 既定の動作(画面のスクロール、項目の選択)を止めるなら true。 */
    keyUp(code) {
      const tap = code === "Enter", swipe = /^Arrow/.test(code);
      if (!tap && !swipe) return false;
      if (now() - shownAt < IGNORE_MS) return true;
      if (swipe) {
        // 1回のスワイプで何度も届くことがある。その間は、確かめる時間が延びるだけにする
        clearTimeout(timer);
        timer = setTimeout(settle, CONFIRM_MS);
        onChange();
      } else if (confirming()) {
        settle();
        onNew();
      } else {
        onToggle();
      }
      return true;
    },
  };
}
