"""Settings-page endpoints: save API keys, test-drive each model, pick a voice.

Keys are written to the firstmate home's gitignored .env (one KEY=value line
each, other lines untouched, file mode 600) and never sent back to the
browser; the app only sees whether a key is set and its last four characters.
Every endpoint sits behind the same loopback-or-token rule as the app.

Test drives make the smallest real call each provider allows and report the
round-trip time, so a wrong key or an unreachable service shows up in the
settings page rather than mid-conversation.
"""

import asyncio
import base64
import json
import os
import re
import time

from aiohttp import web

from .speech import FLUX_URL, TTS_RATE, ElevenLabsTTS

KEYS = {
    "ANTHROPIC_API_KEY": "anthropic",
    "DEEPGRAM_API_KEY": "deepgram",
    "ELEVENLABS_API_KEY": "elevenlabs",
    "OPENAI_API_KEY": "openai",
    "PICOVOICE_ACCESS_KEY": "picovoice",
}
_KEY_LINE = re.compile(r"^\s*(?:export\s+)?([A-Z0-9_]+)\s*=")


def key_status():
    out = {}
    for name, provider in KEYS.items():
        value = os.environ.get(name) or ""
        out[provider] = {"env": name, "set": bool(value),
                         "hint": ("…" + value[-4:]) if len(value) >= 8 else None}
    return out


def write_env(home, name, value):
    """Set or remove one line of <home>/.env, keeping every other line."""
    path = os.path.join(home, ".env")
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        lines = []
    kept = [line for line in lines
            if not (_KEY_LINE.match(line) and _KEY_LINE.match(line).group(1) == name)]
    if value:
        kept.append("{}={}".format(name, value))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write("\n".join(kept) + ("\n" if kept else ""))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)


def write_config(home, name, value):
    base = os.environ.get("FM_CONFIG_OVERRIDE") or os.path.join(home, "config")
    os.makedirs(base, exist_ok=True)
    path = os.path.join(base, name)
    if value:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(value.strip() + "\n")
    elif os.path.exists(path):
        os.remove(path)


class Admin:
    def __init__(self, gateway):
        self.gateway = gateway

    @property
    def settings(self):
        return self.gateway.settings

    @property
    def http(self):
        return self.gateway.http

    def routes(self, app):
        app.router.add_get("/api/setup", self.setup)
        app.router.add_post("/api/keys", self.save_key)
        app.router.add_post("/api/test/{provider}", self.test)
        app.router.add_get("/api/voices", self.voices)
        app.router.add_post("/api/voice", self.save_voice)
        app.router.add_post("/api/echo/enroll", self.enroll)
        app.router.add_post("/api/echo/forget", self.forget_voice)

    def _guard(self, request):
        if not self.gateway.authorized(request):
            raise web.HTTPForbidden()

    async def setup(self, request):
        self._guard(request)
        return web.json_response({"config": self.settings.describe(), "keys": key_status(),
                                  "echo": self.gateway.echo_status(),
                                  "voice_id": self.settings.voice_id,
                                  "live_voice": self.settings.live_voice})

    async def save_key(self, request):
        self._guard(request)
        data = await request.json()
        provider = data.get("provider")
        names = {p: n for n, p in KEYS.items()}
        if provider not in names:
            return web.json_response({"error": "unknown provider"}, status=400)
        value = (data.get("value") or "").strip()
        if value and (len(value) < 8 or any(c.isspace() for c in value)):
            return web.json_response({"error": "that does not look like an API key"}, status=400)
        write_env(self.settings.home, names[provider], value)
        await self.gateway.reload()
        return web.json_response({"keys": key_status(), "config": self.settings.describe()})

    async def save_voice(self, request):
        self._guard(request)
        data = await request.json()
        voice = (data.get("voice_id") or "").strip()
        if voice and not re.fullmatch(r"[A-Za-z0-9]{8,64}", voice):
            return web.json_response({"error": "unexpected voice id"}, status=400)
        write_config(self.settings.home, "jacksparrow-voice-id", voice)
        await self.gateway.reload()
        return web.json_response({"voice_id": self.settings.voice_id,
                                  "config": self.settings.describe()})

    async def voices(self, request):
        self._guard(request)
        key = self.settings.elevenlabs_key
        if not key:
            return web.json_response({"voices": [], "error": "add an ElevenLabs key first"})
        async with self.http.get("https://api.elevenlabs.io/v1/voices",
                                 headers={"xi-api-key": key}) as response:
            if response.status != 200:
                return web.json_response({"voices": [], "error": "ElevenLabs returned {}".format(
                    response.status)})
            data = await response.json()
        voices = [{"id": v.get("voice_id"), "name": v.get("name"),
                   "category": v.get("category")} for v in data.get("voices", [])]
        return web.json_response({"voices": voices})

    # -------------------------------------------------- voice match enrollment

    async def enroll(self, request):
        """Stream the captain's speech (16 kHz PCM) into a voice profile.

        ?start=1 begins a fresh enrollment, ?finish=1 saves the profile when
        it is complete. Each call answers with the percentage reached.
        """
        self._guard(request)
        key = self.settings.picovoice_key
        if not key:
            return web.json_response({"error": "add a Picovoice AccessKey first"}, status=400)
        from .echo import Enroller
        try:
            if request.query.get("start") or self.gateway.enroller is None:
                self.gateway.enroller = await asyncio.to_thread(
                    Enroller, key, self.gateway.profile_path)
            enroller = self.gateway.enroller
            body = await request.read()
            percent = await asyncio.to_thread(enroller.feed, body) if body else enroller.percent
            saved = False
            if request.query.get("finish"):
                percent = await asyncio.to_thread(enroller.finish)
                self.gateway.enroller = None
                saved = percent >= 100.0
                for session in self.gateway.sessions:
                    session.reset_gate()
        except ImportError:
            return web.json_response({"error": "voice match needs: python3 -m pip install "
                                      "-r jacksparrow/requirements-echo.txt"}, status=400)
        except Exception as exc:  # noqa: BLE001 - the page shows the reason
            self.gateway.enroller = None
            return web.json_response({"error": str(exc)[:300]}, status=400)
        return web.json_response({"percent": round(percent, 1), "saved": saved,
                                  "echo": self.gateway.echo_status()})

    async def forget_voice(self, request):
        self._guard(request)
        try:
            os.remove(self.gateway.profile_path)
        except OSError:
            pass
        for session in self.gateway.sessions:
            session.reset_gate()
        return web.json_response({"echo": self.gateway.echo_status()})

    # -------------------------------------------------- test drives

    async def test(self, request):
        self._guard(request)
        provider = request.match_info["provider"]
        runner = {"anthropic": self._test_anthropic, "deepgram": self._test_deepgram,
                  "elevenlabs": self._test_elevenlabs, "openai": self._test_openai,
                  "picovoice": self._test_picovoice}.get(provider)
        if not runner:
            return web.json_response({"ok": False, "detail": "unknown provider"}, status=400)
        started = time.monotonic()
        try:
            result = await asyncio.wait_for(runner(), 20)
        except asyncio.TimeoutError:
            result = {"ok": False, "detail": "no answer within 20 seconds"}
        except Exception as exc:  # noqa: BLE001 - the page shows the reason
            result = {"ok": False, "detail": str(exc)[:300]}
        result["ms"] = int((time.monotonic() - started) * 1000)
        return web.json_response(result)

    async def _test_anthropic(self):
        key = self.settings.anthropic_key
        if not key:
            return {"ok": False, "detail": "ANTHROPIC_API_KEY is not set"}
        body = {"model": self.settings.frontdesk_model, "max_tokens": 30,
                "messages": [{"role": "user", "content": "Reply with exactly: Aye, ready."}]}
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        async with self.http.post("https://api.anthropic.com/v1/messages",
                                  json=body, headers=headers) as response:
            data = await response.json(content_type=None)
            if response.status != 200:
                return {"ok": False, "detail": (data.get("error") or {}).get("message")
                        or "HTTP {}".format(response.status)}
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        return {"ok": True, "detail": "{} answered: {}".format(self.settings.frontdesk_model,
                                                               text.strip())}

    async def _test_deepgram(self):
        key = self.settings.deepgram_key
        if not key:
            return {"ok": False, "detail": "DEEPGRAM_API_KEY is not set"}
        url = "{}?model={}&encoding=linear16&sample_rate=16000".format(
            FLUX_URL, self.settings.stt_model)
        ws = await self.http.ws_connect(url, headers={"Authorization": "Token " + key})
        try:
            await ws.send_bytes(b"\x00\x00" * 1280)     # 80 ms of silence
            await ws.send_str(json.dumps({"type": "CloseStream"}))
        finally:
            await ws.close()
        return {"ok": True, "detail": "Flux ({}) accepted a streaming connection.".format(
            self.settings.stt_model)}

    async def _test_elevenlabs(self):
        key = self.settings.elevenlabs_key
        if not key:
            return {"ok": False, "detail": "ELEVENLABS_API_KEY is not set"}
        if not self.settings.voice_id:
            return {"ok": False, "detail": "key works only once a voice is chosen below"}
        tts = ElevenLabsTTS(self.http, key, self.settings.voice_id, self.settings.tts_model)
        pcm = b""
        async for chunk in tts.stream("Aye, captain. The quartermaster's voice is ready."):
            pcm += chunk
        return {"ok": True, "detail": "{} spoke {:.1f} seconds of audio.".format(
            self.settings.tts_model, len(pcm) / 2 / TTS_RATE),
            "audio": base64.b64encode(pcm).decode("ascii"), "rate": TTS_RATE}

    async def _test_picovoice(self):
        key = self.settings.picovoice_key
        if not key:
            return {"ok": False, "detail": "PICOVOICE_ACCESS_KEY is not set"}
        try:
            import pveagle
        except ImportError:
            return {"ok": False, "detail": "install pveagle: python3 -m pip install "
                    "-r jacksparrow/requirements-echo.txt"}

        def check():
            recognizer = pveagle.create_recognizer(access_key=key)
            try:
                return recognizer.version
            finally:
                recognizer.delete()

        version = await asyncio.to_thread(check)
        return {"ok": True, "detail": "Eagle {} accepted the AccessKey.".format(version)}

    async def _test_openai(self):
        key = self.settings.openai_key
        if not key:
            return {"ok": False, "detail": "OPENAI_API_KEY is not set"}
        from .gptlive import LIVE_URL
        ws = await self.http.ws_connect(LIVE_URL, headers={"Authorization": "Bearer " + key})
        try:
            await ws.send_str(json.dumps({"type": "session.start", "event_id": "test_start",
                                          "session": {"model": self.settings.live_model,
                                                      "delegation": {"type": "client"}}}))
            while True:
                message = await ws.receive()
                if message.type.name != "TEXT":
                    return {"ok": False, "detail": "GPT-Live closed the connection"}
                data = json.loads(message.data)
                if data.get("type") == "session.started":
                    break
                if data.get("type") == "error":
                    error = data.get("error") or {}
                    return {"ok": False, "detail": error.get("message") or json.dumps(error)[:200]}
            await ws.send_str(json.dumps({"type": "session.close", "event_id": "test_close"}))
        finally:
            await ws.close()
        return {"ok": True, "detail": "{} started a session.".format(self.settings.live_model)}
