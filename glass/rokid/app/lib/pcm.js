// マイクから届く WAV の断片を、共通部品が受け取る形(PCM 16 kHz・16 bit・モノラル)に変える。
// 録音の周波数は頼んだ値になるとは限らない(シミュレーターは 48 kHz で返す)ので、ヘッダーの値を使う。
const RATE = 16000;

const tag = (view, at) => String.fromCharCode(...[0, 1, 2, 3].map((i) => view.getUint8(at + i)));

/** ヘッダーがなければ null。 */
function readWav(buffer) {
  const view = new DataView(buffer);
  if (buffer.byteLength < 12 || tag(view, 0) !== "RIFF") return null;
  let rate = RATE, channels = 1;
  for (let at = 12; at + 8 <= buffer.byteLength;) {
    const id = tag(view, at), size = view.getUint32(at + 4, true), body = at + 8;
    if (id === "fmt ") {
      channels = view.getUint16(body + 2, true);
      rate = view.getUint32(body + 4, true);
      const bits = view.getUint16(body + 14, true);
      if (bits !== 16) throw new Error(`未対応の録音形式: ${bits} bit`);
    } else if (id === "data") {
      // 録音中のヘッダーでは、長さが 0 や最大値のことがある。実際に届いた分を使う
      const end = size > 0 ? Math.min(body + size, buffer.byteLength) : buffer.byteLength;
      return { rate, channels, start: body, end };
    }
    at = body + size + (size % 2);
  }
  return { rate, channels, start: buffer.byteLength, end: buffer.byteLength };
}

/** 断片(ArrayBuffer)を順に渡すと、変換した ArrayBuffer を返す。断片の境目で音が途切れないよう、端数を次に回す。 */
export function createPcm16() {
  let format = { rate: RATE, channels: 1 };
  let sum = 0, count = 0, phase = 0;
  return (buffer) => {
    // ヘッダーは断片ごとに付くことも、最初だけのこともある
    const wav = readWav(buffer);
    if (wav) format = wav;
    const { rate, channels } = format;
    if (rate < RATE) throw new Error(`録音の周波数が低すぎる: ${rate} Hz`);
    const view = new DataView(buffer, wav?.start ?? 0, (wav?.end ?? buffer.byteLength) - (wav?.start ?? 0));
    const frames = Math.floor(view.byteLength / 2 / channels);
    const out = new Int16Array(Math.ceil((frames * RATE) / rate) + 1);
    let n = 0;
    for (let i = 0; i < frames; i++) {
      for (let c = 0; c < channels; c++) sum += view.getInt16((i * channels + c) * 2, true) / channels;
      count += 1;
      phase += RATE;
      if (phase < rate) continue;
      phase -= rate;
      out[n++] = Math.round(sum / count); // 間の音を平均して間引く
      sum = count = 0;
    }
    return out.slice(0, n).buffer;
  };
}
