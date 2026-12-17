"""Settings for the Jacksparrow gateway.

Secrets come from the environment, or from the firstmate home's gitignored
`.env`. Optional choices come from one-line files in the home's gitignored
`config/` directory, each overridable by an environment variable:

  config/jacksparrow-port            JACKSPARROW_PORT            default 8787
  config/jacksparrow-host            JACKSPARROW_HOST            default 127.0.0.1
  config/jacksparrow-frontdesk-model JACKSPARROW_FRONTDESK_MODEL default claude-haiku-5-5
  config/jacksparrow-stt-model       JACKSPARROW_STT_MODEL       default flux-general-en
  config/jacksparrow-tts-model       JACKSPARROW_TTS_MODEL       default eleven_flash_v2_5
  config/jacksparrow-voice-id        ELEVENLABS_VOICE_ID         required for spoken replies
  config/jacksparrow-voice-mode      JACKSPARROW_VOICE_MODE      full | brief | text, default brief
  config/jacksparrow-engine          JACKSPARROW_ENGINE          deepgram | gpt-live, default deepgram
  config/jacksparrow-live-model      JACKSPARROW_LIVE_MODEL      default gpt-live-1.1
  config/jacksparrow-live-voice      JACKSPARROW_LIVE_VOICE      default marin
  config/jacksparrow-live-idle       JACKSPARROW_LIVE_IDLE       seconds before an idle GPT-Live session closes, default 180

The engine and voice mode chosen in the app's settings are saved under
state/jacksparrow/settings.json and win over these defaults.

Secrets (environment or .env only, never config/):

  ANTHROPIC_API_KEY    the front desk model; required for live mode
  DEEPGRAM_API_KEY     speech to text; without it the browser's own recognizer is used
  ELEVENLABS_API_KEY   text to speech; without it the browser's own voice is used
  OPENAI_API_KEY       only for the GPT-Live engine
  PICOVOICE_ACCESS_KEY only for echo avoidance's voice match, and only when it is on
"""

import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN_DIR = os.path.join(REPO_ROOT, "bin")
UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")

VOICE_MODES = ("full", "brief", "text")
ENGINES = ("deepgram", "local", "gpt-live")


def firstmate_home():
    """The firstmate home whose records this gateway reads and writes."""
    return os.path.abspath(os.environ.get("FM_HOME") or REPO_ROOT)


def load_dotenv(home):
    """Read KEY=VALUE lines from <home>/.env without overriding the environment."""
    path = os.path.join(home, ".env")
    values = {}
    try:
        with open(path, encoding="utf-8") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export "):]
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                values[key] = value
    except OSError:
        return values
    for key, value in values.items():
        os.environ.setdefault(key, value)
    return values


def _config_file(home, name):
    base = os.environ.get("FM_CONFIG_OVERRIDE") or os.path.join(home, "config")
    try:
        with open(os.path.join(base, name), encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        return None
    return None


def _setting(home, file_name, env_name, default=None):
    value = os.environ.get(env_name)
    if value:
        return value.strip()
    return _config_file(home, file_name) or default


class Settings:
    """Resolved configuration for one gateway process."""

    def __init__(self, home=None, mock=False):
        self.home = os.path.abspath(home or firstmate_home())
        load_dotenv(self.home)
        self.mock = mock
        self.host = _setting(self.home, "jacksparrow-host", "JACKSPARROW_HOST", "127.0.0.1")
        self.port = int(_setting(self.home, "jacksparrow-port", "JACKSPARROW_PORT", "8787"))
        self.frontdesk_model = _setting(
            self.home, "jacksparrow-frontdesk-model", "JACKSPARROW_FRONTDESK_MODEL",
            "claude-haiku-5-5")
        self.stt_model = _setting(
            self.home, "jacksparrow-stt-model", "JACKSPARROW_STT_MODEL", "flux-general-en")
        self.tts_model = _setting(
            self.home, "jacksparrow-tts-model", "JACKSPARROW_TTS_MODEL", "eleven_flash_v2_5")
        self.voice_id = _setting(self.home, "jacksparrow-voice-id", "ELEVENLABS_VOICE_ID")
        mode = _setting(self.home, "jacksparrow-voice-mode", "JACKSPARROW_VOICE_MODE", "brief")
        self.voice_mode = mode if mode in VOICE_MODES else "brief"
        engine = _setting(self.home, "jacksparrow-engine", "JACKSPARROW_ENGINE", "deepgram")
        self.engine = engine if engine in ENGINES else "deepgram"
        self.live_model = _setting(self.home, "jacksparrow-live-model",
                                   "JACKSPARROW_LIVE_MODEL", "gpt-live-1.1")
        self.live_voice = _setting(self.home, "jacksparrow-live-voice",
                                   "JACKSPARROW_LIVE_VOICE", "marin")
        self.live_idle = int(_setting(self.home, "jacksparrow-live-idle",
                                      "JACKSPARROW_LIVE_IDLE", "180"))
        self.openai_key = os.environ.get("OPENAI_API_KEY") or None
        self.picovoice_key = os.environ.get("PICOVOICE_ACCESS_KEY") or None
        self.anthropic_key = os.environ.get("ANTHROPIC_API_KEY") or None
        self.deepgram_key = os.environ.get("DEEPGRAM_API_KEY") or None
        self.elevenlabs_key = os.environ.get("ELEVENLABS_API_KEY") or None

    @property
    def server_stt(self):
        """True when speech is transcribed by Deepgram Flux on the gateway."""
        return bool(self.deepgram_key) and not self.mock

    @property
    def server_tts(self):
        """True when replies are spoken by ElevenLabs on the gateway."""
        return bool(self.elevenlabs_key and self.voice_id) and not self.mock

    def engines(self):
        """Which engines can run here, and why not when one cannot."""
        live_ok = bool(self.openai_key) and not self.mock
        if self.mock:
            live_why = "not available in mock mode"
        elif not self.openai_key:
            live_why = "needs OPENAI_API_KEY"
        else:
            live_why = None
        return {
            "deepgram": {"available": True, "why": None},
            "local": {"available": True, "why": None},   # refined by the gateway
            "gpt-live": {"available": live_ok, "why": live_why},
        }

    def problems(self):
        """What is missing for the full experience; the gateway still starts."""
        if self.mock:
            return []
        missing = []
        if not self.anthropic_key:
            missing.append("no Anthropic key: replies are scripted until you add one "
                           "in Settings")
        return missing

    def describe(self):
        return {
            "home": self.home,
            "mode": "mock" if self.mock else "live",
            "frontdesk_model": (self.frontdesk_model if self.anthropic_key and not self.mock
                                else "scripted"),
            "stt": "flux:" + self.stt_model if self.server_stt else "browser",
            "tts": "elevenlabs:" + self.tts_model if self.server_tts else "browser",
            "voice_mode": self.voice_mode,
            "engine": self.engine,
            "engines": self.engines(),
        }
