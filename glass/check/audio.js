// 確認画面だけで使う音声の入力元。どちらも PCM 16 kHz・16 bit・モノラルを、100 ms ごとに onChunk へ渡す(G2 と同じ間隔)。
const RATE = 16000;
const CHUNK = RATE / 10;

function toPcm16(f32) {
  const out = new Int16Array(f32.length);
  for (let i = 0; i < f32.length; i++) out[i] = Math.max(-1, Math.min(1, f32[i])) * 32767;
  return out;
}

export async function fileChunks(file, onChunk, onEnd) {
  const audio = await new OfflineAudioContext(1, 1, RATE).decodeAudioData(await file.arrayBuffer()); // 16 kHz に変換される
  const mono = new Float32Array(audio.length);
  for (let c = 0; c < audio.numberOfChannels; c++) {
    const ch = audio.getChannelData(c);
    for (let i = 0; i < mono.length; i++) mono[i] += ch[i] / audio.numberOfChannels;
  }
  const began = performance.now();
  let sent = 0;
  const id = setInterval(() => {
    // 経過時間に合わせて送る(タイマーが遅れても、全体の速さは実時間のまま)
    const due = Math.min(mono.length, Math.floor(((performance.now() - began) / 1000) * RATE));
    while (sent < due && (due - sent >= CHUNK || due === mono.length)) {
      onChunk(toPcm16(mono.subarray(sent, Math.min(sent + CHUNK, due))));
      sent = Math.min(sent + CHUNK, due);
    }
    if (sent >= mono.length) { clearInterval(id); onEnd(); }
  }, 50);
  return { close: () => clearInterval(id) };
}

// マイクの周波数のまま受け取り、間の音を平均して 16 kHz に間引く。AudioContext に 16 kHz を頼むと、Firefox 147 までは、マイクをつなげない
const WORKLET = `registerProcessor("pcm", class extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(${CHUNK}); this.n = this.sum = this.count = this.phase = 0; }
  process([input]) {
    for (const v of input[0] ?? []) {
      this.sum += v;
      this.count += 1;
      this.phase += ${RATE};
      if (this.phase < sampleRate) continue;
      this.phase -= sampleRate;
      this.buf[this.n++] = this.sum / this.count;
      this.sum = this.count = 0;
      if (this.n === this.buf.length) { this.port.postMessage(this.buf); this.n = 0; }
    }
    return true;
  }
});`;

/** onDevice(name): 使っているマイクの名前。選んだ覚えのないマイクだと、音が入らない原因になる。 */
export async function micChunks(onChunk, _onEnd, onDevice) {
  // https か localhost でないと、ブラウザがマイクを使わせない
  if (!navigator.mediaDevices) throw Object.assign(new Error(), { name: "InsecureContext" });
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } });
  onDevice?.(stream.getAudioTracks()[0].label);
  // 音は鳴らさない。既定のままだと、スピーカー側が動かない機器で、マイクの処理まで止まる
  const ctx = new AudioContext({ sinkId: { type: "none" } });
  const url = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
  await ctx.audioWorklet.addModule(url);
  URL.revokeObjectURL(url);
  const node = new AudioWorkletNode(ctx, "pcm");
  node.port.onmessage = (e) => onChunk(toPcm16(e.data));
  ctx.createMediaStreamSource(stream).connect(node);
  ctx.resume(); // ブラウザによっては、止まった状態で始まる。動けないと終わらないので、待たない
  return { close: () => { stream.getTracks().forEach((t) => t.stop()); return ctx.close(); } };
}
