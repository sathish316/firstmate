// stt-worker.js - on-device Whisper transcription in a Web Worker.
//
// Runs transformers.js (WebGPU with automatic WASM fallback) so the command
// audio is transcribed on the phone and never leaves it. The model downloads
// once on first use and is cached by the browser; after that it works offline
// on the LAN. If the model cannot load (offline first run, unsupported browser),
// this worker posts an 'error' and stt.js falls back to the Web Speech API.
// Default model per report.md section 5.4: onnx-community/whisper-base.

const MODEL = 'onnx-community/whisper-base';
const CDN = 'https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.7.5';

let transcriber = null;
let loading = null;

async function loadModel() {
  if (transcriber) return transcriber;
  if (loading) return loading;
  loading = (async () => {
    post('status', 'Loading speech model (first time only)...');
    const { pipeline, env } = await import(CDN);
    // Only fetch the hosted model; never look for local files that do not exist.
    env.allowLocalModels = false;
    transcriber = await pipeline('automatic-speech-recognition', MODEL, {
      progress_callback: (p) => {
        if (p.status === 'progress' && p.file && typeof p.progress === 'number') {
          post('status', `Downloading model: ${Math.round(p.progress)}%`);
        }
      },
    });
    post('status', '');
    return transcriber;
  })();
  return loading;
}

function post(type, payload) {
  if (type === 'status') self.postMessage({ type: 'status', text: payload });
  else self.postMessage({ type, ...payload });
}

self.onmessage = async (e) => {
  const msg = e.data;
  try {
    if (msg.type === 'preload') {
      await loadModel();
      return;
    }
    if (msg.type === 'transcribe') {
      const model = await loadModel();
      const out = await model(msg.audio, {
        chunk_length_s: 30,
        stride_length_s: 5,
        language: 'english',
        task: 'transcribe',
      });
      self.postMessage({ type: 'result', text: (out && out.text) || '' });
    }
  } catch (err) {
    self.postMessage({ type: 'error', error: String(err && err.message ? err.message : err) });
  }
};
