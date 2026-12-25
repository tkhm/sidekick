// マイク → PCM。getUserMedia と MediaRecorder を使う。
// wx.media.getRecorderManager は、装着者の声に絞る集音しか選べず、録音の周波数も分からないので使わない。
import { createPcm16 } from "./pcm.js";

const CHUNK_MS = 100;
// 会話の相手の声も拾うため、遠くの音を拾う集音を先に試す。省略時の既定は、装着者の声に絞る wearer
const MODES = ["far-field", "omnidirectional", undefined];

async function open() {
  for (const microphoneMode of MODES) {
    try {
      return await navigator.mediaDevices.getUserMedia({ audio: { ...(microphoneMode && { microphoneMode }), sampleRate: 16000, channelCount: 1 } });
    } catch (e) {
      if (e.name !== "OverconstrainedError" || !microphoneMode) throw e;
    }
  }
}

/** 100 ms ごとに onChunk(ArrayBuffer) を呼ぶ。戻り値の close() で止める。mode は、実際に選ばれた集音。 */
export async function openMic(onChunk, onError) {
  const stream = await open();
  const release = () => stream.getTracks().forEach((t) => t.stop());
  let closed = false;
  try {
    const recorder = new MediaRecorder(stream, { mimeType: "audio/wav" });
    const toPcm = createPcm16();
    let queue = Promise.resolve(); // Blob の読み出しは非同期なので、届いた順に並べる
    const fail = (e) => { if (!closed) { close(); onError(e); } };
    const close = () => {
      if (closed) return;
      closed = true;
      if (recorder.state !== "inactive") recorder.stop();
      release();
    };
    recorder.addEventListener("dataavailable", ({ data }) => {
      queue = queue.then(async () => {
        const buffer = await data.arrayBuffer();
        if (closed) return;
        const pcm = toPcm(buffer);
        if (pcm.byteLength) onChunk(pcm);
      }).catch(fail);
    });
    recorder.addEventListener("error", (e) => fail(e.error ?? new Error("録音エラー")));
    recorder.start(CHUNK_MS);
    return { close, mode: stream.getAudioTracks()[0].getSettings().microphoneMode };
  } catch (e) {
    release();
    throw e;
  }
}
