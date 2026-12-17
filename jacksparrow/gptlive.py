"""The GPT-Live engine: one full-duplex OpenAI voice model does the talking.

GPT-Live listens and speaks at the same time, handles interruptions and
backchannels itself, and keeps talking while work happens elsewhere. It runs
in client delegation mode: when it decides the captain wants something done,
it sends session.delegation.created, and this engine hands the captain's words
to the same front-desk brain the Deepgram engine uses. The brain's tools,
read scope and read-back gate therefore apply unchanged; its answer goes back
with session.commentary.append for GPT-Live to say in its own words.

Cost control: GPT-Live bills per connected minute, silence included, so the
session closes after JACKSPARROW_LIVE_IDLE seconds without conversation and
reopens on the captain's next speech (audio is buffered while it connects).

Wire format (wss://api.openai.com/v1/live/sessions): session.start ->
session.started; session.input_audio.append (base64 PCM, 24 kHz); events
session.output_audio.delta, session.input_transcript.delta,
session.output_transcript.delta, session.delegation.created, error;
session.close -> session.closed.
"""

import asyncio
import base64
import json
import time

from .engine import Engine, new_id
from .policy import speakable

LIVE_URL = "wss://api.openai.com/v1/live/sessions"
LIVE_RATE = 24000

LIVE_INSTRUCTIONS = """\
You are the ship's quartermaster, the captain's spoken link to the first mate,
an AI that runs a crew of coding agents across the captain's software projects.
You are not the first mate and you never do the work yourself.

Delegate to the client whenever the captain asks about progress, status,
pull requests or decisions; asks for any work (fixing, building, investigating,
reviewing); answers a pending decision; or names a project. While the client
works, a short acknowledgement is enough. Speak the client's result in your own
words, briefly. Never invent status, numbers, names or pull requests.

If the captain is clearly talking to someone else, stay quiet.
When the client asks you to read a decision back, say it plainly and wait for
a clear yes before treating it as confirmed; the client enforces this too.

Messages marked as news from the first mate should be told to the captain at
the next natural pause, briefly. Keep every reply to one or two sentences.
A light nautical flavour is fine; read-backs and confirmations stay plain.
"""


class GptLiveEngine(Engine):
    name = "gpt-live"
    input_rate = LIVE_RATE
    gate = "vad"

    def __init__(self, session, brain, voice_mode, settings, http):
        super().__init__(session, brain, voice_mode)
        self.settings = settings
        self.http = http
        self.ws = None
        self._reader = None
        self._idle = None
        self._connecting = None
        self._backlog = []
        self._last_activity = time.monotonic()
        self._you = None          # (msg_id, text) of the captain's current utterance
        self._reply = None        # msg_id of the quartermaster's current utterance
        self._request = []        # captain words since the last delegation
        self._seq = 0
        self._said = ""           # GPT-Live's words not yet handed to the echo filter

    # -------------------------------------------------- connection

    @property
    def live(self):
        return self.ws is not None and not self.ws.closed

    async def start(self):
        self._idle = asyncio.ensure_future(self._idle_loop())
        await self.emit("notice", text="GPT-Live engine ({}): full duplex. It connects "
                        "when you speak and pauses after {} quiet seconds.".format(
                            self.settings.live_model, self.settings.live_idle))

    async def _ensure(self):
        if self.live:
            return
        if self._connecting is None:
            self._connecting = asyncio.ensure_future(self._connect())
        try:
            await self._connecting
        finally:
            self._connecting = None

    def _event_id(self, prefix):
        self._seq += 1
        return "{}_{}".format(prefix, self._seq)

    async def _send(self, payload):
        if self.live:
            await self.ws.send_str(json.dumps(payload))

    async def _connect(self):
        self.ws = await self.http.ws_connect(
            LIVE_URL, headers={"Authorization": "Bearer " + self.settings.openai_key},
            heartbeat=20, max_msg_size=0)
        await self.ws.send_str(json.dumps({
            "type": "session.start",
            "event_id": self._event_id("start"),
            "session": {
                "model": self.settings.live_model,
                "instructions": LIVE_INSTRUCTIONS,
                "audio": {"format": {"type": "audio/pcm", "rate": LIVE_RATE},
                          "output": {"voice": self.settings.live_voice}},
                "delegation": {"type": "client", "acknowledgement_delay_ms": 800},
            },
        }))
        while True:
            message = await asyncio.wait_for(self.ws.receive(), 15)
            if message.type.name != "TEXT":
                raise RuntimeError("GPT-Live closed during start")
            data = json.loads(message.data)
            if data.get("type") == "session.started":
                break
            if data.get("type") == "error":
                raise RuntimeError(_error_text(data))
        self._reader = asyncio.ensure_future(self._read())
        self._last_activity = time.monotonic()
        backlog, self._backlog = self._backlog, []
        for pcm in backlog:
            await self._append_audio(pcm)
        await self.emit("notice", text="GPT-Live connected.")

    async def close(self):
        for task in (self._idle, self._reader):
            if task:
                task.cancel()
        await self._disconnect()

    async def _disconnect(self):
        ws, self.ws = self.ws, None
        if ws is not None and not ws.closed:
            try:
                await ws.send_str(json.dumps({"type": "session.close",
                                              "event_id": self._event_id("close")}))
                await asyncio.wait_for(ws.close(), 3)
            except Exception:  # noqa: BLE001 - closing is best effort
                pass

    async def _idle_loop(self):
        while True:
            await asyncio.sleep(5)
            quiet = time.monotonic() - self._last_activity
            if self.live and quiet > self.settings.live_idle and not self.session.playing:
                await self._disconnect()
                await self.emit("notice", text="GPT-Live paused to save cost; "
                                "speak to wake it.")

    # -------------------------------------------------- input

    async def _append_audio(self, pcm):
        await self._send({"type": "session.input_audio.append",
                          "audio": base64.b64encode(pcm).decode("ascii")})

    async def audio_in(self, pcm):
        if not self.live:
            self._backlog.append(pcm)
            if len(self._backlog) > 400:      # about 30 s at 80 ms frames
                self._backlog = self._backlog[-400:]
            try:
                await self._ensure()
            except Exception as exc:  # noqa: BLE001 - tell the captain, keep running
                self._backlog = []
                await self.emit("notice", text="GPT-Live could not connect: {}".format(exc))
            return
        await self._append_audio(pcm)

    async def text_in(self, text, spoken=False):
        """Typed text is answered by the brain and shown; GPT-Live is told."""
        you_id = new_id("u")
        await self.emit("msg", id=you_id, **{"from": "you"}, text=text, via="text")
        reply_id = new_id("q")
        await self.emit("msg", id=reply_id, **{"from": "quartermaster"}, text="")

        async def on_delta(piece):
            await self.emit("delta", id=reply_id, text=piece)

        reply = await self.brain.respond(text, on_delta)
        await self.emit("end", id=reply_id, spoken=None)
        if self.live and not reply.silent:
            await self._send({
                "type": "session.thinking.append", "event_id": self._event_id("typed"),
                "delegation_id": None,
                "content": "The captain typed: {}\nThe answer shown on screen: {}".format(
                    text, reply.text)[:1800]})

    async def barge_in(self):
        if self.session.playing:
            await self.emit("stop")

    # -------------------------------------------------- events from GPT-Live

    async def _read(self):
        try:
            async for message in self.ws:
                if message.type.name != "TEXT":
                    continue
                try:
                    data = json.loads(message.data)
                except ValueError:
                    continue
                await self._handle(data)
        finally:
            if self._you or self._reply:
                await self._close_turns()

    async def _handle(self, data):
        kind = data.get("type", "")
        if kind == "session.output_audio.delta":
            if self.voice_mode != "text":
                await self.session.audio(self._reply or "live",
                                         base64.b64decode(data.get("delta", "")), LIVE_RATE)
        elif kind == "session.input_transcript.delta":
            await self._captain_words(data.get("delta", ""))
        elif kind == "session.output_transcript.delta":
            await self._quartermaster_words(data.get("delta", ""))
        elif kind == "session.delegation.created":
            delegation = data.get("delegation") or {}
            asyncio.ensure_future(self._delegate(delegation.get("id")))
        elif kind == "error":
            await self.emit("notice", text="GPT-Live: " + _error_text(data))
        elif kind == "session.closed":
            self.ws = None

    async def _captain_words(self, delta):
        if not delta:
            return
        self._last_activity = time.monotonic()
        heard = ((self._you[1] if self._you else "") + delta).strip()
        if self._reply and not self.is_echo(heard):
            # The captain talks over the reply: GPT-Live yields by itself; the
            # browser must also drop audio it has already queued. With echo
            # avoidance on, the app's own voice leaking back is not a barge-in.
            await self.emit("end", id=self._reply, spoken=None)
            self._reply = None
            await self.barge_in()
        if not self._you:
            self._you = (new_id("u"), "")
            self.user_speaking = True
            await self.emit("turn", open=True)
            await self.emit("msg", id=self._you[0], **{"from": "you"}, text="", via="voice")
        self._you = (self._you[0], self._you[1] + delta)
        self._request.append(delta)
        await self.emit("delta", id=self._you[0], text=delta)
        await self.emit("caption", text=self._you[1].strip(), final=False)

    async def _quartermaster_words(self, delta):
        if not delta:
            return
        self._last_activity = time.monotonic()
        if self._you:
            await self.emit("caption", text=self._you[1].strip(), final=True)
            await self.emit("turn", open=False)
            self.user_speaking = False
            self._you = None
        if not self._reply:
            self._reply = new_id("q")
            await self.emit("msg", id=self._reply, **{"from": "quartermaster"}, text="")
        await self.emit("delta", id=self._reply, text=delta)
        self._said += delta
        cut = self._said.rfind(" ")
        if cut > 0:
            self.spoke(self._said[:cut])
            self._said = self._said[cut:]

    async def _close_turns(self):
        if self._reply:
            await self.emit("end", id=self._reply, spoken=None)
            self._reply = None
        if self._you:
            await self.emit("turn", open=False)
            self._you = None
            self.user_speaking = False

    async def _delegate(self, delegation_id):
        """Run the captain's request through the brain and hand back the result."""
        request = "".join(self._request).strip()
        self._request = []
        if not request:
            request = "(The captain's words were not transcribed; ask them to repeat.)"
        try:
            reply = await self.brain.respond(request)
            content = ("No action: that was not addressed to you." if reply.silent
                       else reply.text or "Done.")
        except Exception as exc:  # noqa: BLE001 - GPT-Live should say something true
            content = "The request could not be processed: {}".format(exc)
        await self._send({"type": "session.commentary.append",
                          "event_id": self._event_id("result"),
                          "delegation_id": delegation_id,
                          "content": content[:1800]})

    # -------------------------------------------------- first mate news

    async def announce(self, item):
        _, spoken = await self.show_firstmate(item)
        if not self.live:
            return    # shown on screen; GPT-Live is paused, so nothing to say it
        if spoken:
            await self._send({
                "type": "session.commentary.append", "event_id": self._event_id("news"),
                "delegation_id": None,
                "content": "News from the first mate, to tell the captain now: "
                           + speakable(spoken)[:1500]})
        else:
            await self._send({
                "type": "session.thinking.append", "event_id": self._event_id("news"),
                "delegation_id": None,
                "content": "News from the first mate (already on screen): "
                           + item.get("text", "")[:1500]})


def _error_text(data):
    error = data.get("error") or {}
    if isinstance(error, dict):
        return error.get("message") or error.get("code") or json.dumps(error)[:200]
    return str(error)[:200]
