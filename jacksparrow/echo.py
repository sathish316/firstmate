"""Echo avoidance: keep the app's own voice from being heard as the captain.

The browser's echo cancellation removes most of the app's playback from the
microphone, but not all of it (speakers at volume, Safari, odd devices). When
the captain turns on Echo avoidance in Settings, two more layers run here:

  EchoFilter  (no key)  remembers what the app just said; a transcript that
              mostly repeats those words is the app hearing itself, so it is
              neither an interruption nor a new order. Short barge-in words
              such as "stop" always count.

  VoiceGate   (optional; Picovoice Eagle, PICOVOICE_ACCESS_KEY, pip pveagle)
              scores incoming audio against the captain's enrolled voice and
              replaces everything else with silence before it reaches Deepgram
              or GPT-Live. Audio is delayed by a short look-ahead so the start
              of a sentence is not clipped while the score settles.

Enroller records the captain's voice profile once, from about twenty seconds
of speech, into state/jacksparrow/voice-profile.bin.
"""

import array
import collections
import os
import re
import time

PROFILE_NAME = "voice-profile.bin"
EAGLE_RATE = 16000
BARGE_WORDS = {"stop", "wait", "hold", "quiet", "enough", "pause", "no", "shush", "belay"}
_WORD = re.compile(r"[a-z0-9']+")


def _words(text):
    return _WORD.findall((text or "").lower())


class EchoFilter:
    """Recognises the app's own recent words coming back through the mic."""

    def __init__(self, window_seconds=15.0, clock=time.monotonic):
        self._spoken = collections.deque()
        self._window = window_seconds
        self._clock = clock

    def spoke(self, text):
        words = _words(text)
        if words:
            self._spoken.append((self._clock(), words))
        self._expire()

    def _expire(self):
        limit = self._clock() - self._window
        while self._spoken and self._spoken[0][0] < limit:
            self._spoken.popleft()

    def is_echo(self, transcript):
        """True when the transcript is mostly the app's own recent speech."""
        self._expire()
        heard = _words(transcript)
        if not heard or not self._spoken:
            return False
        if any(w in BARGE_WORDS for w in heard[:3]):
            return False
        recent = [w for _, words in self._spoken for w in words]
        if len(heard) < 3:
            return all(w in set(recent) for w in heard)
        pairs = set(zip(recent, recent[1:]))
        heard_pairs = list(zip(heard, heard[1:]))
        matched = sum(1 for p in heard_pairs if p in pairs)
        return matched / len(heard_pairs) >= 0.6


# ------------------------------------------------------------------ voice match

def eagle_status(access_key, profile_path):
    """Whether voice match can run, and the reason when it cannot."""
    try:
        import pveagle  # noqa: F401
    except ImportError:
        return {"available": False, "enrolled": os.path.exists(profile_path),
                "why": "install it with: python3 -m pip install -r jacksparrow/requirements-echo.txt"}
    if not access_key:
        return {"available": False, "enrolled": os.path.exists(profile_path),
                "why": "add a Picovoice AccessKey"}
    if not os.path.exists(profile_path):
        return {"available": False, "enrolled": False, "why": "record your voice first"}
    return {"available": True, "enrolled": True, "why": None}


def _to_16k(samples, rate):
    if rate == EAGLE_RATE:
        return samples
    step = rate / EAGLE_RATE
    return array.array("h", (samples[int(i * step)] for i in range(int(len(samples) / step))))


class VoiceGate:
    """Passes the captain's voice, silences everything else.

    scorer(pcm16k_samples) -> score in 0..1 or None (not enough voice yet).
    The real scorer wraps Picovoice Eagle; tests pass a stand-in.
    """

    def __init__(self, scorer, min_samples, threshold=0.5, lookahead_ms=400,
                 hold_ms=700, clock=time.monotonic):
        self.scorer = scorer
        self.min_samples = max(int(min_samples), 1)
        self.threshold = threshold
        self.lookahead_ms = lookahead_ms
        self.hold_ms = hold_ms
        self._clock = clock
        self._window = array.array("h")
        self._delay = collections.deque()
        self._delay_samples = 0
        self._open_until = 0.0
        self._since_score = 0

    def _score(self, samples16):
        self._window.extend(samples16)
        if len(self._window) > self.min_samples * 2:
            del self._window[:len(self._window) - self.min_samples * 2]
        self._since_score += len(samples16)
        if len(self._window) < self.min_samples or self._since_score < EAGLE_RATE // 8:
            return
        self._since_score = 0
        score = self.scorer(self._window[-self.min_samples:])
        if score is not None and score >= self.threshold:
            self._open_until = self._clock() + self.hold_ms / 1000.0

    def process(self, pcm, rate):
        """Take one chunk of 16-bit PCM; return a chunk of the same total length.

        Output lags input by the look-ahead, and is silence wherever the
        captain's voice was not recognised.
        """
        samples = array.array("h")
        samples.frombytes(pcm[:len(pcm) - len(pcm) % 2])
        self._score(_to_16k(samples, rate))
        self._delay.append(samples)
        self._delay_samples += len(samples)
        keep = int(rate * self.lookahead_ms / 1000)
        out = array.array("h")
        open_now = self._clock() < self._open_until
        while self._delay and self._delay_samples - len(self._delay[0]) >= keep:
            chunk = self._delay.popleft()
            self._delay_samples -= len(chunk)
            out.extend(chunk if open_now else array.array("h", bytes(2 * len(chunk))))
        return out.tobytes()


def eagle_gate(access_key, profile_path, threshold=0.5):
    """Build a VoiceGate backed by Picovoice Eagle and the enrolled profile."""
    import pveagle
    with open(profile_path, "rb") as handle:
        profile = pveagle.EagleProfile.from_bytes(handle.read())
    recognizer = pveagle.create_recognizer(access_key=access_key)

    def scorer(samples):
        scores = recognizer.process(samples, [profile])
        return scores[0] if scores else None

    gate = VoiceGate(scorer, getattr(recognizer, "min_process_samples", EAGLE_RATE // 2),
                     threshold=threshold)
    gate.close = recognizer.delete
    return gate


class Enroller:
    """Builds the captain's voice profile from streamed 16 kHz speech."""

    def __init__(self, access_key, profile_path):
        import pveagle
        self._pveagle = pveagle
        self.profiler = pveagle.create_profiler(access_key=access_key)
        self.profile_path = profile_path
        self.frame = self.profiler.frame_length
        self._pending = array.array("h")
        self.percent = 0.0

    def feed(self, pcm):
        self._pending.frombytes(pcm[:len(pcm) - len(pcm) % 2])
        while len(self._pending) >= self.frame:
            chunk = self._pending[:self.frame]
            del self._pending[:self.frame]
            self.percent = self.profiler.enroll(chunk)
        return self.percent

    def finish(self):
        """Save the profile when enrollment is complete; return the percentage."""
        if self.percent < 100.0:
            self.percent = self.profiler.flush()
        if self.percent >= 100.0:
            data = self.profiler.export().to_bytes()
            tmp = self.profile_path + ".tmp"
            with open(tmp, "wb") as handle:
                handle.write(data)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.profile_path)
        self.profiler.delete()
        return self.percent
