"""Speech in and out for the Deepgram engine.

FluxSTT streams the captain's microphone to Deepgram Flux, which transcribes
and also decides when a turn has ended, so no push-to-talk is needed.
ElevenLabsTTS turns a sentence into 24 kHz 16-bit mono PCM, streamed in
chunks so playback starts before synthesis finishes.

Both use aiohttp and hold one ClientSession for the life of the gateway.
"""

import asyncio
import json
from urllib.parse import urlencode

FLUX_URL = "wss://api.deepgram.com/v2/listen"
ELEVEN_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream"

STT_RATE = 16000   # what Flux is asked to accept
TTS_RATE = 24000   # what ElevenLabs is asked to return, and what the browser plays


class FluxSTT:
    """One Flux streaming connection.

    on_event receives Flux turn events as dicts with an "event" key:
    StartOfTurn, Update, EagerEndOfTurn, TurnResumed, EndOfTurn.
    """

    def __init__(self, http, api_key, model, on_event, eot_threshold=0.7,
                 eot_timeout_ms=5000):
        self.http = http
        self.api_key = api_key
        self.model = model
        self.on_event = on_event
        self.params = {
            "model": model, "encoding": "linear16", "sample_rate": STT_RATE,
            "eot_threshold": eot_threshold, "eot_timeout_ms": eot_timeout_ms,
        }
        self.ws = None
        self._reader = None
        self._backlog = []
        self._opening = None

    @property
    def open(self):
        return self.ws is not None and not self.ws.closed

    async def connect(self):
        if self.open:
            return
        if self._opening:
            await self._opening
            return
        self._opening = asyncio.ensure_future(self._connect())
        try:
            await self._opening
        finally:
            self._opening = None

    async def _connect(self):
        url = FLUX_URL + "?" + urlencode(self.params)
        self.ws = await self.http.ws_connect(
            url, headers={"Authorization": "Token " + self.api_key}, heartbeat=20)
        self._reader = asyncio.ensure_future(self._read())
        backlog, self._backlog = self._backlog, []
        for chunk in backlog:
            await self.ws.send_bytes(chunk)

    async def send(self, pcm):
        """Send 16 kHz PCM; audio that arrives while connecting is kept, not lost."""
        if not self.open:
            self._backlog.append(pcm)
            if not self._opening:
                asyncio.ensure_future(self.connect())
            return
        await self.ws.send_bytes(pcm)

    async def _read(self):
        async for message in self.ws:
            if message.type.name != "TEXT":
                continue
            try:
                data = json.loads(message.data)
            except ValueError:
                continue
            if data.get("event"):
                await self.on_event(data)
            elif data.get("type") == "Error":
                await self.on_event({"event": "Error", "description": data.get("description")})

    async def close(self):
        ws, self.ws = self.ws, None
        self._backlog = []
        if ws is not None and not ws.closed:
            try:
                await ws.send_str(json.dumps({"type": "CloseStream"}))
                await asyncio.wait_for(ws.close(), 2)
            except Exception:  # noqa: BLE001 - closing is best effort
                pass
        if self._reader:
            self._reader.cancel()
            self._reader = None


class ElevenLabsTTS:
    """Sentence-at-a-time synthesis, streamed as raw PCM chunks."""

    def __init__(self, http, api_key, voice_id, model):
        self.http = http
        self.api_key = api_key
        self.voice_id = voice_id
        self.model = model

    async def stream(self, text):
        """Yield PCM chunks (even byte counts) for one sentence."""
        url = ELEVEN_URL.format(voice=self.voice_id) + "?output_format=pcm_24000"
        payload = {"text": text, "model_id": self.model}
        headers = {"xi-api-key": self.api_key, "Content-Type": "application/json"}
        carry = b""
        async with self.http.post(url, json=payload, headers=headers) as response:
            if response.status != 200:
                detail = (await response.text())[:200]
                raise RuntimeError("ElevenLabs returned {}: {}".format(response.status, detail))
            async for chunk in response.content.iter_chunked(4800):
                data = carry + chunk
                cut = len(data) - (len(data) % 2)
                carry = data[cut:]
                if cut:
                    yield data[:cut]
