"""The Deepgram engine: Flux hears, Claude Haiku thinks, ElevenLabs speaks.

Half duplex in the models, full duplex in the plumbing: the microphone stays
open while a reply plays, and a new turn from the captain (Flux StartOfTurn)
stops playback at once. Without a Deepgram key the browser's own speech
recognizer supplies final transcripts; without an ElevenLabs key the browser's
own voice speaks. The behaviour is otherwise the same.
"""

import asyncio

from .engine import Engine, new_id
from .policy import VIEW_TITLES, SentenceBuffer, speakable, split_sentences, view_request
from .speech import STT_RATE, TTS_RATE, ElevenLabsTTS, FluxSTT


class CascadeEngine(Engine):
    name = "deepgram"
    input_rate = STT_RATE
    gate = "vad"

    def __init__(self, session, brain, voice_mode, settings, http):
        super().__init__(session, brain, voice_mode)
        self.settings = settings
        self.stt = None
        self.tts = None
        if settings.server_stt:
            self.stt = FluxSTT(http, settings.deepgram_key, settings.stt_model, self._on_flux)
        if settings.server_tts:
            self.tts = ElevenLabsTTS(http, settings.elevenlabs_key, settings.voice_id,
                                     settings.tts_model)
        self._speech = asyncio.Queue()
        self._speaker = None
        self._reply = None
        self._playing_id = None
        self._heard = []      # sentences actually sent for playback this reply
        self._echo_turn = False

    # -------------------------------------------------- lifecycle

    async def start(self):
        self._speaker = asyncio.ensure_future(self._speak_loop())
        await self.emit("notice", text=self._describe())

    def _describe(self):
        hear = "Deepgram Flux" if self.stt else "this browser's recognizer"
        say = "ElevenLabs" if self.tts else "this browser's voice"
        return "Deepgram engine: hearing with {}, speaking with {}.".format(hear, say)

    async def close(self):
        if self.stt:
            await self.stt.close()
        for task in (self._speaker, self._reply):
            if task:
                task.cancel()

    # -------------------------------------------------- input

    async def audio_in(self, pcm):
        if self.stt:
            await self.stt.send(pcm)

    async def mic(self, open_):
        # The browser stops sending after a quiet spell; closing Flux then
        # stops the meter. It reconnects on the next speech, buffering audio.
        if not open_ and self.stt:
            await self.stt.close()

    async def _on_flux(self, event):
        kind = event.get("event")
        text = (event.get("transcript") or "").strip()
        if kind == "StartOfTurn":
            # With echo avoidance on, the app's own voice leaking back is not
            # a barge-in; the turn is watched until it proves to be the captain.
            # Local Whisper turns start with no words yet; while the app is
            # talking, such a turn is held until its transcript shows whose it is.
            tentative = (not text and self.session.playing
                         and self.session.gateway.prefs.get("echo"))
            self._echo_turn = self.session.playing and (tentative or self.is_echo(text))
            self.user_speaking = not self._echo_turn
            if not self._echo_turn:
                await self.emit("turn", open=True)
                await self.barge_in()
                await self.emit("caption", text=text, final=False)
        elif kind in ("Update", "EagerEndOfTurn", "TurnResumed"):
            if self._echo_turn and text and not self.is_echo(text):
                self._echo_turn = False
                self.user_speaking = True
                await self.emit("turn", open=True)
                await self.barge_in()
            if text and not self._echo_turn:
                await self.emit("caption", text=text, final=False)
        elif kind == "EndOfTurn":
            echo = self.is_echo(text) if text else self._echo_turn
            self._echo_turn = False
            self.user_speaking = False
            await self.emit("turn", open=False)
            if echo:
                return
            await self.emit("caption", text=text, final=True)
            if text:
                await self.handle_turn(text, spoken=True)
        elif kind == "Error":
            await self.emit("notice", text="Speech recognition error: {}".format(
                event.get("description") or "unknown"))

    async def text_in(self, text, spoken=False):
        if spoken and self.is_echo(text):
            return
        await self.handle_turn(text, spoken=spoken)

    async def handle_turn(self, text, spoken):
        """A finished captain turn, spoken or typed. A newer turn wins."""
        if self._reply and not self._reply.done():
            self._reply.cancel()
            await self.barge_in()
        self._reply = asyncio.ensure_future(self._answer(text, spoken))

    # -------------------------------------------------- replying

    async def _answer(self, text, spoken):
        you_id = new_id("u")
        await self.emit("msg", id=you_id, **{"from": "you"}, text=text,
                        via="voice" if spoken else "text")
        view = view_request(text)
        if view:
            # "Show the crew board" is navigation, not an order: no model call.
            await self.emit("navigate", view=view)
            reply_id = new_id("q")
            line = "Opening {}.".format(VIEW_TITLES[view])
            await self.emit("msg", id=reply_id, **{"from": "quartermaster"}, text=line)
            await self.emit("end", id=reply_id, spoken=None)
            await self._queue_speech(reply_id, line)
            return
        reply_id = new_id("q")
        buffer = SentenceBuffer()
        started = False
        self._heard = []

        async def on_delta(piece):
            nonlocal started
            if not started:
                started = True
                await self.emit("msg", id=reply_id, **{"from": "quartermaster"}, text="")
            await self.emit("delta", id=reply_id, text=piece)
            for sentence in buffer.feed(piece):
                await self._queue_speech(reply_id, sentence)

        try:
            reply = await self.brain.respond(text, on_delta)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the captain hears about it, not a stack trace
            await self.emit("notice", text="The front desk failed: {}".format(exc))
            return
        if reply.silent:
            await self.emit("msg_ignored", id=you_id)
            return
        for sentence in buffer.flush():
            await self._queue_speech(reply_id, sentence)
        if started:
            await self.emit("end", id=reply_id, spoken=None)

    async def _queue_speech(self, msg_id, sentence):
        if self.voice_mode == "text":
            return
        line = speakable(sentence)
        if line:
            await self._speech.put((msg_id, line))

    async def _speak_loop(self):
        while True:
            msg_id, line = await self._speech.get()
            self._playing_id = msg_id
            self._heard.append(line)
            self.spoke(line)
            if not self.tts:
                await self.emit("say", id=msg_id, text=line)
                continue
            try:
                async for chunk in self.tts.stream(line):
                    await self.session.audio(msg_id, chunk, TTS_RATE)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - fall back to the browser voice
                await self.emit("notice", text="Voice synthesis failed ({}); "
                                "using the browser voice.".format(exc))
                await self.emit("say", id=msg_id, text=line)

    async def barge_in(self):
        """Stop talking: drop queued speech, cut synthesis, tell the browser."""
        dropped = 0
        while not self._speech.empty():
            self._speech.get_nowait()
            dropped += 1
        # session.playing is the browser's own report of its playback queue,
        # so a reply that already finished playing is not marked interrupted.
        talking = dropped > 0 or self.session.playing
        if self._speaker and talking:
            self._speaker.cancel()
            self._speaker = asyncio.ensure_future(self._speak_loop())
            if self._heard:
                self.brain.mark_interrupted(" ".join(self._heard))
        self._playing_id = None
        if talking:
            await self.emit("stop")

    # -------------------------------------------------- first mate news

    async def announce(self, item):
        msg_id, spoken = await self.show_firstmate(item)
        if spoken:
            for sentence in split_sentences(spoken) or [spoken]:
                await self._queue_speech(msg_id, sentence)
