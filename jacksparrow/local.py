"""Local mode: Whisper hears, Claude Haiku thinks, Kokoro speaks, on this machine.

Speech never leaves the computer; only the front desk's text exchange goes to
Anthropic (or nothing at all, with the scripted brain). It reuses the TTS/STT
engine unchanged by giving it local stand-ins for Deepgram and ElevenLabs:

  LocalSTT   segments the open microphone into turns by voice energy (a
             turn ends after a configurable silence), emits the same
             StartOfTurn / EndOfTurn events Flux does, and transcribes each
             finished turn with faster-whisper.
  LocalTTS   synthesizes each sentence with kokoro-onnx at 24 kHz and yields
             16-bit PCM chunks, like ElevenLabsTTS.

Whisper is not a streaming model, so there are no live captions while the
captain speaks, and the reply starts after the turn is transcribed.
"""

import array
import asyncio
import math

from .cascade import CascadeEngine
from .speech import STT_RATE, TTS_RATE

_MODELS = {}


def _whisper(path):
    if path not in _MODELS:
        from faster_whisper import WhisperModel
        _MODELS[path] = WhisperModel(path, device="auto", compute_type="default")
    return _MODELS[path]


def _kokoro(model_path, voices_path):
    key = (model_path, voices_path)
    if key not in _MODELS:
        from kokoro_onnx import Kokoro
        _MODELS[key] = Kokoro(model_path, voices_path)
    return _MODELS[key]


class LocalSTT:
    """Energy-gated turn segmentation plus Whisper transcription."""

    FRAME = STT_RATE // 50        # 20 ms

    def __init__(self, model_path, language, on_event, end_silence_ms=800, min_speech_ms=200):
        self.model_path = model_path
        self.language = None if language in (None, "", "auto") else language
        self.on_event = on_event
        self.end_frames = max(1, end_silence_ms // 20)
        self.start_frames = max(1, min_speech_ms // 20)
        self._pending = array.array("h")
        self._pre = []
        self._turn = None
        self._voiced_run = 0
        self._silent_run = 0
        self._noise = 300.0
        self._jobs = set()
        self.open = True

    async def warm(self):
        await asyncio.to_thread(_whisper, self.model_path)

    async def send(self, pcm):
        self._pending.frombytes(pcm[:len(pcm) - len(pcm) % 2])
        while len(self._pending) >= self.FRAME:
            frame = self._pending[:self.FRAME]
            del self._pending[:self.FRAME]
            await self._frame(frame)

    async def _frame(self, frame):
        rms = math.sqrt(sum(s * s for s in frame) / len(frame))
        voiced = rms > max(self._noise * 3, 500)
        if not voiced:
            self._noise = self._noise * 0.98 + rms * 0.02
        if self._turn is None:
            self._pre.append(frame)
            self._pre = self._pre[-15:]                     # 300 ms of lead-in
            self._voiced_run = self._voiced_run + 1 if voiced else 0
            if self._voiced_run >= self.start_frames:
                self._turn = array.array("h")
                for f in self._pre:
                    self._turn.extend(f)
                self._pre = []
                self._silent_run = 0
                await self.on_event({"event": "StartOfTurn", "transcript": ""})
            return
        self._turn.extend(frame)
        self._silent_run = 0 if voiced else self._silent_run + 1
        too_long = len(self._turn) > STT_RATE * 60
        if self._silent_run >= self.end_frames or too_long:
            audio, self._turn, self._voiced_run = self._turn, None, 0
            job = asyncio.ensure_future(self._finish(audio))
            self._jobs.add(job)
            job.add_done_callback(self._jobs.discard)

    async def _finish(self, audio):
        try:
            text = await asyncio.to_thread(self._transcribe, audio)
        except Exception as exc:  # noqa: BLE001 - reported, the next turn still works
            await self.on_event({"event": "Error", "description": "Whisper: {}".format(exc)})
            text = ""
        await self.on_event({"event": "EndOfTurn", "transcript": text})

    def _transcribe(self, audio):
        import numpy as np
        samples = np.frombuffer(audio.tobytes(), dtype="<i2").astype(np.float32) / 32768.0
        segments, _ = _whisper(self.model_path).transcribe(
            samples, language=self.language, beam_size=1, vad_filter=False,
            condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments).strip()

    async def close(self):
        if self._turn is not None:
            audio, self._turn = self._turn, None
            await self._finish(audio)


class LocalTTS:
    """Kokoro synthesis, one sentence at a time, as 24 kHz PCM chunks."""

    def __init__(self, model_path, voices_path, voice, speed=1.0, lang="en-gb"):
        self.model_path = model_path
        self.voices_path = voices_path
        self.voice = voice
        self.speed = speed
        self.lang = lang

    async def warm(self):
        await asyncio.to_thread(_kokoro, self.model_path, self.voices_path)

    def voices(self):
        return _kokoro(self.model_path, self.voices_path).get_voices()

    def _synth(self, text):
        import numpy as np
        audio, rate = _kokoro(self.model_path, self.voices_path).create(
            text, voice=self.voice, speed=self.speed, lang=self.lang)
        if rate != TTS_RATE:
            raise RuntimeError("Kokoro returned {} Hz, expected {}".format(rate, TTS_RATE))
        return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()

    async def stream(self, text):
        pcm = await asyncio.to_thread(self._synth, text)
        step = 4800 * 2
        for i in range(0, len(pcm), step):
            yield pcm[i:i + step]


class LocalEngine(CascadeEngine):
    name = "local"

    def __init__(self, session, brain, voice_mode, settings, http, local):
        super().__init__(session, brain, voice_mode, settings, http)
        self.stt = None
        self.tts = None
        self.local = local or {}
        if local.get("whisper_path"):
            self.stt = LocalSTT(local["whisper_path"], local.get("language", "en"),
                                self._on_flux, end_silence_ms=local.get("end_silence_ms", 800))
        if local.get("kokoro_path"):
            self.tts = LocalTTS(local["kokoro_path"], local["voices_path"], local.get("voice", "bm_george"),
                                speed=float(local.get("speed", 1.0)),
                                lang="en-gb" if local.get("voice", "").startswith("b") else "en-us")

    def _describe(self):
        hear = "Whisper ({})".format(self.local.get("whisper")) if self.stt else "this browser's recognizer"
        say = "Kokoro ({})".format(self.local.get("voice")) if self.tts else "this browser's voice"
        return "Local engine: hearing with {}, speaking with {}. Loading models…".format(hear, say)

    async def start(self):
        await super().start()
        asyncio.ensure_future(self._warm())

    async def _warm(self):
        try:
            for part in (self.stt, self.tts):
                if part:
                    await part.warm()
            await self.emit("notice", text="Local models loaded.")
        except Exception as exc:  # noqa: BLE001 - say what failed, keep text working
            await self.emit("notice", text="A local model failed to load: {}".format(exc))

    async def mic(self, open_):
        # Unlike Flux, a closed mic finishes any turn in progress instead of
        # dropping a connection.
        if not open_ and self.stt:
            await self.stt.close()
