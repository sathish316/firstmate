"""The Jacksparrow gateway process: serves the app and runs the voice engines.

One process per firstmate home. It serves jacksparrow/ui/index.html, holds one
WebSocket per open app window, runs the chosen engine for each window, and
polls firstmate's records for replies, alerts and status every two seconds.

Browser <-> gateway protocol (JSON text frames, {"t": kind, ...}):

  from the app   hello | text {text} | transcript {text} | mic {open}
                 playback {playing} | barge | settings {engine?, voice_mode?}
                 decide {id, answer}
  to the app     hello {config, settings, input_rate, gate, status}
                 status {...} | settings {...} | engine events (engine.py)
  binary         app -> gateway: 16-bit mono PCM at hello.input_rate
                 gateway -> app: 4-byte little-endian sample rate, then PCM

Only the most recently used window speaks first-mate news aloud; every window
shows it. Binding to anything but loopback requires a token (printed at start).
"""

import asyncio
import ipaddress
import json
import os
import re
import secrets
import struct

from aiohttp import ClientSession, WSMsgType, web

from .activity import Activity
from .admin import Admin
from .bridge import Bridge, BridgeError
from .cascade import CascadeEngine
from .config import ENGINES, UI_DIR, VOICE_MODES, Settings
from .echo import PROFILE_NAME, EchoFilter, eagle_gate, eagle_status
from .frontdesk import FrontDesk, MockFrontDesk, ToolBox
from .gptlive import GptLiveEngine
from .local import LocalEngine
from .local_catalog import Catalog, packages
from .policy import Confirmations, order_announcements


class Session:
    """One open app window."""

    def __init__(self, gateway, ws):
        self.gateway = gateway
        self.ws = ws
        self.engine = None
        self.playing = False
        self.gate = None
        self.gate_failed = False

    def reset_gate(self):
        if self.gate is not None and hasattr(self.gate, "close"):
            try:
                self.gate.close()
            except Exception:  # noqa: BLE001 - releasing is best effort
                pass
        self.gate = None
        self.gate_failed = False

    async def feed_audio(self, pcm):
        """Microphone audio in; with voice match on, only the captain's voice passes."""
        if not self.engine:
            return
        gateway = self.gateway
        if gateway.prefs.get("echo") and gateway.echo_status()["voice_match"]["available"]:
            if self.gate is None and not self.gate_failed:
                try:
                    self.gate = eagle_gate(gateway.settings.picovoice_key, gateway.profile_path)
                except Exception as exc:  # noqa: BLE001 - keep listening without the gate
                    self.gate_failed = True
                    await self.send_event("notice", text="Voice match could not start ({}); "
                                          "listening without it.".format(exc))
            if self.gate is not None:
                pcm = self.gate.process(pcm, self.engine.input_rate)
        if pcm:
            await self.engine.audio_in(pcm)

    async def send_event(self, kind, **fields):
        if not self.ws.closed:
            await self.ws.send_str(json.dumps(dict(fields, t=kind)))

    async def audio(self, msg_id, pcm, rate):
        if not self.ws.closed and pcm:
            await self.ws.send_bytes(struct.pack("<I", rate) + pcm)

    async def use_engine(self, name):
        self.reset_gate()
        if self.engine:
            await self.engine.close()
            self.engine = None
        self.engine = self.gateway.make_engine(name, self)
        await self.engine.start()
        await self.send_event("engine", name=self.engine.name,
                              input_rate=self.engine.input_rate, gate=self.engine.gate)


class Gateway:
    def __init__(self, settings):
        self.settings = settings
        self.bridge = Bridge(settings.home)
        self.confirmations = Confirmations()
        self.toolbox = ToolBox(self.bridge, self.confirmations)
        self.brain = self._make_brain()
        self.sessions = []
        self.active = None
        self.http = None
        self.prefs_path = os.path.join(self.bridge.own_state, "settings.json")
        self.catalog = Catalog(self.bridge.own_state)
        self.install_job = {}
        self.activity = Activity(settings.home, self.bridge)
        self.prefs = self._load_prefs()
        self.last_status = None
        self._bind = (settings.host, settings.port)
        self.echo_filter = EchoFilter()
        self.profile_path = os.path.join(self.bridge.own_state, PROFILE_NAME)
        self.enroller = None
        self.token = os.environ.get("JACKSPARROW_TOKEN") or None
        if not self.token and not _is_loopback(settings.host):
            self.token = secrets.token_urlsafe(16)

    def _make_brain(self):
        # Without an Anthropic key the scripted brain stands in, so the app can
        # start with no keys at all and be set up from its Settings page.
        if self.settings.mock or not self.settings.anthropic_key:
            return MockFrontDesk(self.toolbox)
        return FrontDesk(self.settings, self.toolbox)

    async def reload(self):
        """Re-read keys and config after the Settings page changes them."""
        self.settings = Settings(home=self.settings.home, mock=self.settings.mock)
        self.settings.host, self.settings.port = self._bind
        self.brain = self._make_brain()
        if not self.engines()[self.prefs["engine"]]["available"]:
            self.prefs["engine"] = "deepgram"
            self._save_prefs()
        for session in list(self.sessions):
            await session.send_event("hello", config=self.describe(),
                                     settings=self.prefs, echo=self.echo_status(),
                                     projects=self.bridge.projects())
            await session.use_engine(self.prefs["engine"])

    # -------------------------------------------------- preferences

    def _load_prefs(self):
        prefs = {"engine": self.settings.engine, "voice_mode": self.settings.voice_mode,
                 "echo": False, "local": dict(LOCAL_DEFAULTS), "sample_data": False,
                 "views": dict(VIEW_DEFAULTS), "theme": "night"}
        try:
            with open(self.prefs_path, encoding="utf-8") as handle:
                saved = json.load(handle)
        except (OSError, ValueError):
            saved = {}
        if saved.get("engine") in ENGINES:
            prefs["engine"] = saved["engine"]
        if saved.get("voice_mode") in VOICE_MODES:
            prefs["voice_mode"] = saved["voice_mode"]
        if isinstance(saved.get("echo"), bool):
            prefs["echo"] = saved["echo"]
        prefs["local"].update(_clean_local(saved.get("local")))
        _apply_view_prefs(prefs, saved)
        self.prefs = prefs
        if not self.engines()[prefs["engine"]]["available"]:
            prefs["engine"] = "deepgram"
        return prefs

    def local_config(self):
        """Resolved local-mode choices, with paths only for installed models."""
        local = dict(self.prefs.get("local") or LOCAL_DEFAULTS)
        installed = self.catalog.installed()
        if local["whisper"] in installed["whisper"]:
            local["whisper_path"] = self.catalog.whisper_dir(local["whisper"])
        if local["kokoro"] in installed["kokoro"]:
            local["kokoro_path"] = self.catalog.kokoro_path(local["kokoro"])
            local["voices_path"] = self.catalog.voices_path(local["kokoro"])
        return local

    def engines(self):
        """Engine availability, including whether local models are ready."""
        out = self.settings.engines()
        if self.settings.mock:
            out["local"] = {"available": False, "why": "not available in mock mode"}
            return out
        pk = packages()
        local = self.local_config()
        if not pk["whisper"]["installed"]:
            out["local"] = {"available": False, "why": "install the local engines in Settings"}
        elif "whisper_path" not in local:
            out["local"] = {"available": False, "why": "download a Whisper model in Settings"}
        return out

    def _save_prefs(self):
        tmp = self.prefs_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(self.prefs, handle)
        os.replace(tmp, self.prefs_path)

    def describe(self):
        return dict(self.settings.describe(), engines=self.engines())

    def echo_status(self):
        """Echo avoidance as the app shows it; voice match only matters when on."""
        return {"enabled": bool(self.prefs.get("echo")),
                "voice_match": eagle_status(self.settings.picovoice_key, self.profile_path)}

    def make_engine(self, name, session):
        mode = self.prefs["voice_mode"]
        if name == "local":
            return LocalEngine(session, self.brain, mode, self.settings, self.http,
                               self.local_config())
        if name == "gpt-live":
            return GptLiveEngine(session, self.brain, mode, self.settings, self.http)
        return CascadeEngine(session, self.brain, mode, self.settings, self.http)

    # -------------------------------------------------- lifecycle

    async def on_startup(self, app):
        self.http = ClientSession()
        self.catalog.http = self.http
        await asyncio.to_thread(self.bridge.start_cursors)
        app["poller"] = asyncio.ensure_future(self._poll())

    async def on_cleanup(self, app):
        app["poller"].cancel()
        for session in list(self.sessions):
            if session.engine:
                await session.engine.close()
        await self.http.close()

    # -------------------------------------------------- http

    def authorized(self, request):
        return not self.token or request.query.get("token") == self.token

    async def index(self, request):
        if not self.authorized(request):
            return web.Response(status=403, text="Add ?token=... from the gateway's startup line.")
        return web.FileResponse(os.path.join(UI_DIR, "index.html"),
                                headers={"Content-Type": "text/html; charset=utf-8"})

    async def view_script(self, request):
        name = request.match_info["name"]
        path = os.path.join(UI_DIR, "views", name)
        if not re.fullmatch(r"[a-z]+\.js", name) or not os.path.isfile(path):
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": "text/javascript; charset=utf-8"})

    async def static(self, request):
        name = request.match_info["name"]
        if name not in ("app.js", "settings.js", "views.js"):
            raise web.HTTPNotFound()
        return web.FileResponse(os.path.join(UI_DIR, name),
                                headers={"Content-Type": "text/javascript; charset=utf-8"})

    async def websocket(self, request):
        if not self.authorized(request):
            return web.Response(status=403)
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=4 * 1024 * 1024)
        await ws.prepare(request)
        session = Session(self, ws)
        self.sessions.append(session)
        self.active = session
        try:
            async for message in ws:
                if message.type == WSMsgType.BINARY:
                    await session.feed_audio(message.data)
                elif message.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(message.data)
                    except ValueError:
                        continue
                    await self._handle(session, data)
        finally:
            self.sessions.remove(session)
            if self.active is session:
                self.active = self.sessions[-1] if self.sessions else None
            if session.engine:
                await session.engine.close()
        return ws

    # -------------------------------------------------- app messages

    async def _handle(self, session, data):
        kind = data.get("t")
        if kind in ("text", "transcript", "mic", "decide"):
            self.active = session
        if kind == "hello":
            await session.send_event("hello", config=self.describe(),
                                     settings=self.prefs, echo=self.echo_status(),
                                     projects=self.bridge.projects())
            await session.use_engine(self.prefs["engine"])
            await session.send_event("status", **await self._status())
        elif kind == "text" and data.get("text", "").strip():
            await session.engine.text_in(data["text"].strip())
        elif kind == "transcript" and data.get("text", "").strip():
            await session.engine.text_in(data["text"].strip(), spoken=True)
        elif kind == "mic":
            await session.engine.mic(bool(data.get("open")))
        elif kind == "playback":
            session.playing = bool(data.get("playing"))
        elif kind == "barge":
            if not session.engine.is_echo(data.get("text") or ""):
                await session.engine.barge_in()
        elif kind == "settings":
            await self._settings(session, data)
        elif kind == "decide":
            await self._decide(session, data)

    async def _settings(self, session, data):
        engine = data.get("engine")
        mode = data.get("voice_mode")
        restart = False
        if isinstance(data.get("local"), dict):
            self.prefs["local"].update(_clean_local(data["local"]))
            restart = self.prefs["engine"] == "local"
        _apply_view_prefs(self.prefs, data)
        if isinstance(data.get("echo"), bool):
            self.prefs["echo"] = data["echo"]
            for other in self.sessions:
                other.reset_gate()
        if mode in VOICE_MODES:
            self.prefs["voice_mode"] = mode
            for other in self.sessions:
                if other.engine:
                    other.engine.set_voice_mode(mode)
        if engine in ENGINES and engine != self.prefs["engine"]:
            available = self.engines()[engine]
            if not available["available"]:
                await session.send_event("notice", text="{} is unavailable: {}.".format(
                    engine, available["why"]))
            else:
                self.prefs["engine"] = engine
                restart = True
        if restart:
            for other in self.sessions:
                await other.use_engine(self.prefs["engine"])
        self._save_prefs()
        for other in self.sessions:
            await other.send_event("settings", echo_status=self.echo_status(), **self.prefs)
        if "sample_data" in data:
            self.last_status = await self._status()
            for other in self.sessions:
                await other.send_event("status", **self.last_status)

    async def _decide(self, session, data):
        """A tap on a decision card is explicit, so no read-back is needed."""
        decision_id = (data.get("id") or "").strip()
        answer = (data.get("answer") or "").strip()
        if not decision_id or not answer:
            return
        if self.prefs.get("sample_data") and self.bridge.decision_title(decision_id) is None:
            # A sample decision is not in firstmate's records: answer only in the app.
            await session.send_event("notice", text="Sample data: your answer ({}) was not sent "
                                     "to the first mate.".format(answer[:80]))
            return
        try:
            await asyncio.to_thread(self.bridge.answer_decision, decision_id, answer)
            text = "Your answer ({}) is with the first mate.".format(answer)
        except BridgeError as exc:
            text = "That answer could not be passed on: {}".format(exc)
        await session.send_event("notice", text=text)

    # -------------------------------------------------- firstmate news

    async def _status(self):
        if self.prefs.get("sample_data"):
            from .activity import sample
            fleet = sample()
            stages = [t["stage"] for t in fleet["tasks"]]
            return {"working": sum(s in ("working", "checking", "blocked") for s in stages),
                    "waiting_on_you": len(fleet["decisions"]), "ready_to_review": stages.count("review"),
                    "decisions": [{"id": d["id"], "title": d["title"]} for d in fleet["decisions"]],
                    "first_mate_listening": True, "sample": True}
        try:
            status = await asyncio.to_thread(self.bridge.status_for_screen)
        except Exception as exc:  # noqa: BLE001 - the screen says so instead of crashing
            status = {"error": str(exc)}
        ready = await asyncio.to_thread(self.bridge.ready)
        status["first_mate_listening"] = bool(ready.get("can_receive"))
        return status

    async def _poll(self):
        while True:
            await asyncio.sleep(2)
            if not self.sessions:
                continue
            try:
                await self._poll_once()
            except Exception as exc:  # noqa: BLE001 - polling must survive a bad record
                for session in self.sessions:
                    await session.send_event("notice", text="Reading firstmate failed: {}".format(exc))

    async def _poll_once(self):
        items = []
        for reply in await asyncio.to_thread(self.bridge.new_replies):
            items.append({"priority": "outcome", "text": reply["text"]})
        items.extend(await asyncio.to_thread(self.bridge.new_alerts))
        for item in order_announcements(items):
            speaker = self.active
            for session in self.sessions:
                if session is speaker and session.engine:
                    await session.engine.announce(item)
                else:
                    await _show_quietly(session, item)
        status = await self._status()
        if status != self.last_status:
            self.last_status = status
            for session in self.sessions:
                await session.send_event("status", **status)


VIEWS = ("crew", "log", "decisions", "prs", "workers", "projects", "specs", "usage")
VIEW_DEFAULTS = {name: True for name in VIEWS}
THEMES = ("night", "parchment", "kraken", "sunset")


def _apply_view_prefs(prefs, data):
    """Merge the views, sample-data and theme settings, ignoring anything unknown."""
    if not isinstance(data, dict):
        return
    if isinstance(data.get("sample_data"), bool):
        prefs["sample_data"] = data["sample_data"]
    if isinstance(data.get("views"), dict):
        for name, on in data["views"].items():
            if name in VIEWS and isinstance(on, bool):
                prefs["views"][name] = on
    if data.get("theme") in THEMES:
        prefs["theme"] = data["theme"]


LOCAL_DEFAULTS = {"whisper": "small.en", "kokoro": "kokoro-v1.0.int8", "voice": "bm_george",
                  "speed": 1.0, "language": "en", "end_silence_ms": 800}


def _clean_local(data):
    """Keep only known local-mode settings, with sane types and ranges."""
    out = {}
    if not isinstance(data, dict):
        return out
    for key in ("whisper", "kokoro", "voice", "language"):
        value = data.get(key)
        if isinstance(value, str) and 0 < len(value) <= 64 and value.replace("-", "").replace(
                ".", "").replace("_", "").isalnum():
            out[key] = value
    try:
        if "speed" in data:
            out["speed"] = min(2.0, max(0.5, float(data["speed"])))
        if "end_silence_ms" in data:
            out["end_silence_ms"] = min(3000, max(300, int(data["end_silence_ms"])))
    except (TypeError, ValueError):
        pass
    return out


async def _show_quietly(session, item):
    from .engine import new_id
    msg_id = new_id("f")
    await session.send_event("msg", id=msg_id, text="", priority=item.get("priority"),
                             url=item.get("url"), **{"from": "firstmate"})
    await session.send_event("delta", id=msg_id, text=item.get("text", ""))
    await session.send_event("end", id=msg_id, spoken=None)


def _is_loopback(host):
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def build_app(settings):
    gateway = Gateway(settings)
    app = web.Application()
    app["gateway"] = gateway
    app.router.add_get("/", gateway.index)
    app.router.add_get("/ws", gateway.websocket)
    app.router.add_get("/views/{name}", gateway.view_script)
    app.router.add_get("/{name}", gateway.static)
    Admin(gateway).routes(app)
    app.on_startup.append(gateway.on_startup)
    app.on_cleanup.append(gateway.on_cleanup)
    return app
