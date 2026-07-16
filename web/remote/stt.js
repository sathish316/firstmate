// stt.js - client-side dictation controller.
//
// Preferred path: capture mic audio, downsample to 16 kHz mono PCM, and run
// Whisper on-device in a Web Worker (stt-worker.js) so audio never leaves the
// phone. Falls back to the browser Web Speech API when the WASM model cannot
// load, and disables cleanly when no mic/recognition is available. The typed
// command box always works regardless. Design: report.md sections 5.1-5.4.

const WHISPER_SAMPLE_RATE = 16000;

export function createDictation({ onStatus, onState, onText, onUnavailable }) {
  const secure = window.isSecureContext;
  const hasGetUserMedia = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  if (!secure) {
    onUnavailable('Microphone needs HTTPS (the bridge provides it).');
    return { toggle() {} };
  }
  if (!hasGetUserMedia && !SpeechRecognition) {
    onUnavailable('No microphone API available in this browser.');
    return { toggle() {} };
  }

  let recording = false;
  let worker = null;
  let workerBroken = false;
  let audioCtx = null;
  let mediaStream = null;
  let processor = null;
  let source = null;
  let chunks = [];
  let webSpeech = null;

  function ensureWorker() {
    if (worker || workerBroken) return worker;
    try {
      worker = new Worker('stt-worker.js', { type: 'module' });
      worker.onmessage = (e) => {
        const msg = e.data;
        if (msg.type === 'status') onStatus(msg.text);
        else if (msg.type === 'result') {
          onStatus('');
          if (msg.text && msg.text.trim()) onText(msg.text.trim());
        } else if (msg.type === 'error') {
          workerBroken = true;
          onStatus('On-device model unavailable; using browser speech.');
        }
      };
      worker.onerror = () => {
        workerBroken = true;
      };
    } catch {
      workerBroken = true;
    }
    return worker;
  }

  // --- Whisper-in-worker path ----------------------------------------------
  async function startCapture() {
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    source = audioCtx.createMediaStreamSource(mediaStream);
    processor = audioCtx.createScriptProcessor(4096, 1, 1);
    chunks = [];
    processor.onaudioprocess = (e) => {
      chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    };
    source.connect(processor);
    processor.connect(audioCtx.destination);
  }

  function stopCapture() {
    if (processor) { processor.disconnect(); processor.onaudioprocess = null; }
    if (source) source.disconnect();
    if (mediaStream) mediaStream.getTracks().forEach((t) => t.stop());
    const rate = audioCtx ? audioCtx.sampleRate : WHISPER_SAMPLE_RATE;
    if (audioCtx) audioCtx.close();
    audioCtx = mediaStream = processor = source = null;
    const merged = mergeChunks(chunks);
    chunks = [];
    return downsample(merged, rate, WHISPER_SAMPLE_RATE);
  }

  async function toggleWhisper() {
    if (!recording) {
      try {
        await startCapture();
        recording = true;
        onState('recording');
        onStatus('Listening... tap the mic again to transcribe.');
      } catch {
        onStatus('Microphone permission denied.');
      }
      return;
    }
    recording = false;
    onState('loading');
    onStatus('Transcribing on device...');
    const audio = stopCapture();
    const w = ensureWorker();
    if (workerBroken || !w) {
      onState('idle');
      return fallbackTranscribeUnavailable();
    }
    w.postMessage({ type: 'transcribe', audio, sampleRate: WHISPER_SAMPLE_RATE }, [audio.buffer]);
    onState('idle');
  }

  function fallbackTranscribeUnavailable() {
    if (SpeechRecognition) {
      onStatus('Using browser speech recognition next time.');
    } else {
      onStatus('Dictation unavailable; type the command instead.');
    }
  }

  // --- Web Speech API path (fallback) --------------------------------------
  function toggleWebSpeech() {
    if (recording && webSpeech) {
      webSpeech.stop();
      return;
    }
    webSpeech = new SpeechRecognition();
    webSpeech.lang = navigator.language || 'en-US';
    webSpeech.interimResults = false;
    webSpeech.maxAlternatives = 1;
    webSpeech.onstart = () => { recording = true; onState('recording'); onStatus('Listening...'); };
    webSpeech.onerror = (e) => { onStatus(`Speech error: ${e.error}`); };
    webSpeech.onend = () => { recording = false; onState('idle'); onStatus(''); };
    webSpeech.onresult = (e) => {
      const text = e.results[0][0].transcript;
      if (text) onText(text);
    };
    webSpeech.start();
  }

  function toggle() {
    // Prefer on-device Whisper; use Web Speech only once the worker is known broken.
    if (workerBroken && SpeechRecognition) {
      toggleWebSpeech();
      return;
    }
    if (hasGetUserMedia) {
      toggleWhisper();
    } else if (SpeechRecognition) {
      toggleWebSpeech();
    }
  }

  // Warm the model in the background so the first transcription is faster.
  ensureWorker()?.postMessage({ type: 'preload' });

  return { toggle };
}

function mergeChunks(chunks) {
  let total = 0;
  for (const c of chunks) total += c.length;
  const out = new Float32Array(total);
  let offset = 0;
  for (const c of chunks) { out.set(c, offset); offset += c.length; }
  return out;
}

// Linear-interpolation downsample to the target rate (Whisper expects 16 kHz).
function downsample(input, inputRate, targetRate) {
  if (inputRate === targetRate || input.length === 0) return input;
  const ratio = inputRate / targetRate;
  const outLen = Math.floor(input.length / ratio);
  const out = new Float32Array(outLen);
  for (let i = 0; i < outLen; i += 1) {
    const pos = i * ratio;
    const lo = Math.floor(pos);
    const hi = Math.min(lo + 1, input.length - 1);
    const frac = pos - lo;
    out[i] = input[lo] * (1 - frac) + input[hi] * frac;
  }
  return out;
}
