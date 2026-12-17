"""What every voice engine shares.

An engine owns one conversation with the captain: it takes microphone audio
and typed text in, and sends events and audio out through the session. The
session (server.py) neither knows nor cares which engine is running, so the
app's settings can switch engines at any time.

Events an engine emits (all go to the browser as JSON):

  caption   {"text", "final"}          live transcript of what the captain said
  turn      {"open": bool}             the captain started or finished a turn
  msg       {"id", "from", "text"}     a new message: from you|quartermaster|firstmate
  delta     {"id", "text"}             streamed text for a message
  end       {"id", "spoken"}           message finished; spoken = what was read aloud
  say       {"id", "text"}             speak this with the browser's own voice
  stop      {}                         stop playback now (barge-in)
  notice    {"text"}                   a status line for the screen, not the thread

Audio goes out as binary PCM through session.audio(msg_id, pcm, rate).
"""

import asyncio
import itertools

from .policy import needs_summary, speakable

_ids = itertools.count(1)


def new_id(prefix="m"):
    return "{}{}".format(prefix, next(_ids))


class Engine:
    name = "base"
    input_rate = 16000     # what the browser should send
    gate = "vad"           # "vad": stream only around speech; "open": stream continuously

    def __init__(self, session, brain, voice_mode):
        self.session = session
        self.brain = brain
        self.voice_mode = voice_mode
        self.user_speaking = False

    async def emit(self, kind, **fields):
        await self.session.send_event(kind, **fields)

    # -------------------------------------------------- echo avoidance

    def spoke(self, text):
        """Remember what the app said, so it can recognise its own echo."""
        gateway = getattr(self.session, "gateway", None)
        if gateway is not None:
            gateway.echo_filter.spoke(text)

    def is_echo(self, transcript):
        """True only when echo avoidance is on and this is the app hearing itself."""
        gateway = getattr(self.session, "gateway", None)
        return bool(gateway is not None and gateway.prefs.get("echo")
                    and gateway.echo_filter.is_echo(transcript))

    # -------------------------------------------------- lifecycle and input

    async def start(self):
        return None

    async def close(self):
        return None

    async def audio_in(self, pcm):
        return None

    async def mic(self, open_):
        return None

    async def text_in(self, text):
        raise NotImplementedError

    async def barge_in(self):
        return None

    def set_voice_mode(self, mode):
        self.voice_mode = mode

    # -------------------------------------------------- first mate news

    async def spoken_version(self, item):
        """What to say aloud for a first-mate message, or None for text mode."""
        if self.voice_mode == "text":
            return None
        if item.get("spoken"):
            return item["spoken"]
        text = item.get("text", "")
        if needs_summary(text, self.voice_mode):
            return await self.brain.summarize(text)
        return speakable(text)

    async def wait_for_quiet(self, limit=20.0):
        """Never talk over the captain: hold news until their turn ends."""
        waited = 0.0
        while self.user_speaking and waited < limit:
            await asyncio.sleep(0.2)
            waited += 0.2

    async def show_firstmate(self, item):
        """Put a first-mate message on screen; return (msg_id, spoken)."""
        await self.wait_for_quiet()
        msg_id = new_id("f")
        await self.emit("msg", id=msg_id, **{"from": "firstmate"},
                        text="", priority=item.get("priority", "outcome"),
                        url=item.get("url"))
        await self.emit("delta", id=msg_id, text=item.get("text", ""))
        spoken = await self.spoken_version(item)
        self.brain.add_firstmate(item.get("text", ""), spoken)
        await self.emit("end", id=msg_id, spoken=spoken,
                        brief=bool(spoken) and self.voice_mode == "brief")
        return msg_id, spoken

    async def announce(self, item):
        raise NotImplementedError
