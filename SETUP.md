# Jacksparrow setup

Jacksparrow is a voice and text app for talking to your first mate while it runs your crew in the background.
This page gets you from a fresh clone to talking, and lists every model and key each voice mode needs.
How it works inside is in [ARCHITECTURE.md](ARCHITECTURE.md).

There are three voice modes, switchable at any time from the app's top bar (**Cloud**, **Local**, **Duplex**):

| | Cloud STT/TTS | Local STT/TTS | Full duplex |
| --- | --- | --- | --- |
| Hears you | Deepgram Flux | Whisper, on this computer | GPT-Live |
| Thinks and runs tools | Claude Haiku | Claude Haiku | Claude Haiku (GPT-Live hands tasks to it) |
| Speaks | ElevenLabs | Kokoro, on this computer | GPT-Live |
| Talking over it | It stops and listens | It stops and listens | It listens while it talks |
| Keys needed | Anthropic, Deepgram, ElevenLabs | Anthropic only | OpenAI, Anthropic |
| Rough cost for one person | cents per hour of actual speech | Claude text only | about $3 per connected hour |

Echo avoidance (section 3b) is an optional extra for any mode, and the desktop app (section 6b) wraps everything in one window.

You never hold a button in either mode: one tap on the compass opens the microphone, and the app works out when you have finished speaking.

## 1. Get started

1. **Set up firstmate itself.**
   You need git, the GitHub CLI signed in (`gh auth login`) and one first-mate agent (Claude Code, Pi, Grok, Cursor, Codex, OpenCode, Oh My Pi or Antigravity).
   The [README](README.md) covers this.
2. **Install Python 3.10 or newer and the gateway's two packages:**

   ```sh
   python3 -m pip install -r jacksparrow/requirements.txt
   ```

3. **Start the first mate** in the repository folder, as usual:

   ```sh
   claude        # or: pi, grok --trust, codex, ...
   ```

4. **Start the gateway** in a second terminal, from the same folder:

   ```sh
   python3 -m jacksparrow
   ```

   It prints `Jacksparrow is listening at http://localhost:8787/`.
   It starts even with no keys; until you add an Anthropic key, replies are scripted.
5. **Open that address** in Chrome, Edge or Safari, tap ⚙ for Settings, and work through section 2 or 3 below.
6. **Put on headphones or AirPods**, go back to the deck, and tap the compass.
   Say "how are things going?" or give an order such as "fix the flaky login test in the web project".

To look around with no keys and no network at all, run `python3 -m jacksparrow --mock`.
Opening `jacksparrow/ui/index.html` on its own shows a scripted demo.

## 2. Cloud STT/TTS mode: every model and key

This is the default mode and the cheapest.
Add each key on the Settings page (paste, **Save**, then **Test drive**), or put them in the firstmate home's `.env` file yourself (section 4).

### Anthropic: Claude Haiku (required)

- **What it does:** the front desk. It understands what you said, answers status questions from firstmate's records, hands real work to the first mate, and runs the read-back for decisions.
- **Model:** `claude-haiku-5-5` by default (change with `config/jacksparrow-frontdesk-model`).
- **Get a key:** sign in at [console.anthropic.com](https://console.anthropic.com/settings/keys), open **API keys**, choose **Create key**, and add a payment method or credits under **Billing**.
- **Setting:** `ANTHROPIC_API_KEY`.
- **Test drive:** asks Haiku to reply "Aye, ready." and shows the round trip.

### Deepgram: Flux speech to text (recommended)

- **What it does:** transcribes your speech as you talk and decides when your turn has ended, which is what replaces a push-to-talk button.
  When you start speaking while the app is talking, Flux's start-of-turn signal stops playback.
- **Model:** `flux-general-en` for English.
  If you mix languages (Hindi and English, for example), set `config/jacksparrow-stt-model` to `flux-general-multi` and check that your languages are covered in Deepgram's docs.
- **Get a key:** sign up at [console.deepgram.com](https://console.deepgram.com/), open **API Keys**, and create one with member permissions.
  New accounts include free credit.
- **Setting:** `DEEPGRAM_API_KEY`.
- **Without it:** the browser's own speech recognizer is used (best in Chrome and Edge).
  It is less accurate, and it cannot hear you while the app is speaking unless you wear headphones.
- **Test drive:** opens a Flux streaming connection and closes it.

### ElevenLabs: the quartermaster's voice (recommended)

- **What it does:** speaks every reply, sentence by sentence, so audio starts before the reply is finished.
- **Model:** `eleven_flash_v2_5` by default, chosen for low latency.
  `eleven_v4_turbo` is equally quick and more expressive (set `config/jacksparrow-tts-model`).
- **Get a key:** sign up at [elevenlabs.io](https://elevenlabs.io/app/settings/api-keys), open **Settings → API keys**, and create a key with text-to-speech access.
- **Pick a voice:** after saving the key, the Settings page lists your voices under **Quartermaster's voice**; choose one, tap **Use voice**, then **Play sample**.
  For an original pirate voice, create one in ElevenLabs **Voice Design** from a description (for example: "a weathered old quartermaster, deep gravelly voice, warm West Country burr, unhurried and dry-humoured"), save it, and pick it here.
  Don't clone or imitate a real actor's voice: ElevenLabs' terms forbid impersonation and it blocks well-known voices.
- **Settings:** `ELEVENLABS_API_KEY`, and the voice in `config/jacksparrow-voice-id` (or `ELEVENLABS_VOICE_ID`).
- **Without it:** the browser's own voice speaks.
- **Test drive:** speaks one line in your chosen voice.

### Check it end to end

1. On Settings, all three test drives show ✓.
2. Under **Voice engine**, TTS/STT mode shows ✓ Anthropic ✓ Deepgram ✓ ElevenLabs.
3. On the deck, tap the compass and ask "what's waiting on me?".
   You should hear an answer within about two seconds, and see it in the thread.

## 2b. Local STT/TTS mode: every model and package

Your voice is transcribed and spoken on this computer; only the text exchange with Claude Haiku leaves it (and nothing does with scripted replies).
Everything is set up from **Settings → Local STT/TTS**:

1. **Install the engines.** Tap **Install engines**, or run `python3 -m pip install -r jacksparrow/requirements-local.txt`.
   This adds [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (Whisper speech to text) and [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) (Kokoro text to speech).
   Restart the gateway after the first install. **Update engines** upgrades both later.
2. **Refresh the catalog.** It checks the installed faster-whisper's model list, Hugging Face for model sizes, and the kokoro-onnx GitHub releases for the newest model files.
   The app also ships a built-in list, so this step is optional.
3. **Download a Whisper model** and tap **Use**.
   `small.en` (about 480 MB) is a good start for English; `large-v3-turbo` (about 1.6 GB) is near the most accurate and still quick on a recent Mac or a GPU; `tiny.en` and `base.en` suit slow machines.
   Use a model without `.en` and set **Language** to "Detect language" if you speak other languages.
4. **Download a Kokoro model** and tap **Use**.
   `kokoro-v1.0.int8` (about 90 MB plus a voices file) is fast on a laptop CPU; `kokoro-v1.0` is full quality.
5. **Pick a voice.** British male voices (`bm_george`, `bm_fable`, `bm_lewis`, `bm_daniel`) make the best quartermaster and are marked as pirate picks.
   Adjust **speed**, and how long a silence ends your turn (800 ms by default).
6. **Test voice** speaks a line; **Test hearing** records four seconds and shows what Whisper heard.
7. Add the **Anthropic** key on the same tab for real answers (section 2).

Models are saved under `state/jacksparrow/models/` in your firstmate home, which git ignores; **Delete** removes one.
Whisper is not a streaming model, so there are no live captions while you speak, and the reply starts once your turn is transcribed.

## 3. Full duplex mode: every model and key

In this mode one voice model listens while it talks, so you can interrupt it, and it can keep talking while work happens.
Claude Haiku still does every action, so the same safety rules apply in both modes.

### OpenAI: GPT-Live 1.1 (required)

- **What it does:** the voice. It hears you, speaks, handles interruptions, and hands anything that needs doing to Jacksparrow, which passes it to Claude Haiku and gives GPT-Live the answer to say.
- **Model:** `gpt-live-1.1` (set `config/jacksparrow-live-model`).
- **Voice:** `marin` by default (set `config/jacksparrow-live-voice` to another GPT-Live voice name).
- **Get a key:** sign in at [platform.openai.com](https://platform.openai.com/api-keys), open **API keys**, create a secret key, and make sure the project has billing set up and access to GPT-Live.
- **Setting:** `OPENAI_API_KEY`.
- **Cost:** OpenAI bills about $0.05 per connected minute, silence included.
  To keep that down, Jacksparrow closes the session after 180 quiet seconds and reopens it when you next speak (set `config/jacksparrow-live-idle`).
- **Test drive:** starts a GPT-Live session and closes it.

### Anthropic: Claude Haiku (required)

The same key and model as TTS/STT mode (section 2).
Without it, full duplex still talks, but actions run on the scripted stand-in.

### Deepgram and ElevenLabs

Not used in full duplex mode.

### Check it end to end

1. On Settings, the OpenAI and Anthropic test drives show ✓, and full duplex mode shows ✓ OpenAI ✓ Anthropic.
2. Tap **Duplex** in the top bar, then the compass, and talk.
   The first words may take a second while the session connects.

## 3b. Echo avoidance (optional, any mode)

Turn on **Settings → Echo avoidance** if the app hears itself, for example on laptop speakers.
With headphones or AirPods it is usually unnecessary.

- **Always on with the switch, no key:** transcripts that repeat what the app just said are ignored, and the app needs louder, longer speech to interrupt itself. "Stop" and "wait" always interrupt.
- **Voice match, optional:** Picovoice Eagle learns your voice on this computer, then only audio that sounds like you reaches Deepgram, Whisper or GPT-Live.
  1. Get a free **AccessKey** at [console.picovoice.ai](https://console.picovoice.ai/) and save it on the same page (setting `PICOVOICE_ACCESS_KEY`).
  2. Install Eagle: `python3 -m pip install -r jacksparrow/requirements-echo.txt`.
  3. Tap **Record my voice** and read anything aloud for about twenty seconds.

The Picovoice key and package are only needed when the switch is on.

## 4. Configuration reference

Keys live in the firstmate home's `.env` file, which git ignores.
The Settings page writes it for you with owner-only permissions and never shows a saved key again in full.

```sh
# <firstmate home>/.env
ANTHROPIC_API_KEY=...
DEEPGRAM_API_KEY=...
ELEVENLABS_API_KEY=...
OPENAI_API_KEY=...
PICOVOICE_ACCESS_KEY=...   # only for echo avoidance's voice match
```

Other choices are one-line files in the home's `config/` folder (also ignored by git); each has an environment variable that overrides it.
`python3 -m jacksparrow --check` prints what the gateway resolved.

| File in `config/` | Environment | Default | Meaning |
| --- | --- | --- | --- |
| `jacksparrow-engine` | `JACKSPARROW_ENGINE` | `deepgram` | Starting engine: `deepgram` (Cloud), `local` or `gpt-live` (full duplex) |
| `jacksparrow-voice-mode` | `JACKSPARROW_VOICE_MODE` | `brief` | Spoken replies: `full`, `brief` or `text` (silent) |
| `jacksparrow-frontdesk-model` | `JACKSPARROW_FRONTDESK_MODEL` | `claude-haiku-5-5` | Claude model for the front desk |
| `jacksparrow-stt-model` | `JACKSPARROW_STT_MODEL` | `flux-general-en` | Deepgram Flux model |
| `jacksparrow-tts-model` | `JACKSPARROW_TTS_MODEL` | `eleven_flash_v2_5` | ElevenLabs model |
| `jacksparrow-voice-id` | `ELEVENLABS_VOICE_ID` | none | ElevenLabs voice |
| `jacksparrow-live-model` | `JACKSPARROW_LIVE_MODEL` | `gpt-live-1.1` | GPT-Live model |
| `jacksparrow-live-voice` | `JACKSPARROW_LIVE_VOICE` | `marin` | GPT-Live voice |
| `jacksparrow-live-idle` | `JACKSPARROW_LIVE_IDLE` | `180` | Seconds before an idle GPT-Live session closes |
| `jacksparrow-host` | `JACKSPARROW_HOST` | `127.0.0.1` | Address the gateway listens on |
| `jacksparrow-port` | `JACKSPARROW_PORT` | `8787` | Port |

The engine, spoken-reply, echo avoidance and local-mode choices you make in the app are saved in `state/jacksparrow/settings.json` and win over the first two rows.
The firstmate voice read scope still applies to anything a model hears: by default the front desk gets counts only, and `config/voice-read-scope` set to `full` lets it name open work ([docs/voice-relay.md](docs/voice-relay.md#what-it-may-read)).

## 5. Make the first mate talk back

When the gateway first starts it creates `state/jacksparrow/` in the firstmate home.
A first mate that sees that folder loads the `jacksparrow-voice` skill, which tells it to:

- mirror every captain-facing outcome, decision request or failure through `bin/fm-captain-say.sh`, so the app shows and speaks it;
- reply to every voice note with `bin/fm-inbox.sh reply`, so you hear what happened;
- treat a decision answer from the app as your own word, recorded through its usual decision records.

If your first mate was already running before the gateway's first start, restart it or say `/updatefirstmate` once so it picks up the skill.
You can send a test message yourself:

```sh
bin/fm-captain-say.sh --priority decision -- "Pull request 42 is green with low risk. Shall I merge it?"
```

## 6. Use it from your phone

Browsers only open the microphone on `localhost` or over HTTPS, so reach the gateway through a private HTTPS tunnel rather than a plain LAN address.
With [Tailscale](https://tailscale.com/) on both the computer and the phone, current versions can do this in one command:

```sh
tailscale serve --bg 8787
```

Then open the `https://…ts.net` address it prints on your phone.
If you instead bind the gateway to a network address (`--host 0.0.0.0`), it requires a token and prints the full URL with `?token=…` at startup; keep that URL private.

## 6a. Views, themes and sample data

The tab bar under the header switches between **Voice** (the conversation) and seven views of what the first mate and crew are doing:

| Tab | Shows |
| --- | --- |
| Crew board | Every task as a card in a column per stage: queued, at work, checking, ready for review, blocked, landed |
| Ship's log | A searchable timeline of starts, progress, pull requests, landings, blockers and decisions |
| Decisions | Everything waiting on you, with context, and Approve, Reject or Reply |
| Pull requests | Open pull requests with checks, review state, size and age |
| Workers | A read-only live view of a worker's terminal |
| Projects | Per project: at work, queued, ready for review, needs you, last landed, how it ships |
| Specs | Specs (markdown) and artifacts (HTML) grouped by the skill that produced them |
| Usage | What the crew's models and the voice providers cost |

On a wide desktop window the conversation stays beside the open view.
The views read firstmate's own records (the fleet snapshot, status logs and outbox); checks, reviews and usage are not fetched live yet, so those columns say so.

**Getting documents into Specs.** Any of three ways, and they combine:

- A skill announces each document it finishes:
  `bin/fm-artifact-publish.sh --skill architecture --project api --title "Rate limiting" -- projects/api/docs/architecture/rate-limiting.md`.
  Markdown files show as specs and HTML files as artifacts; publishing the same file again moves it to the top.
- A skill that already writes to a known place is mapped once in `config/jacksparrow-artifacts.json`, for example
  `{"architecture": ["projects/*/docs/architecture/*.md"], "implementation-spec": ["projects/*/specs/*.md"]}`.
- Investigation reports firstmate keeps (`data/<id>/report.md`) appear under "investigations" automatically.

Only files inside the firstmate home (projects included) are listed, and HTML artifacts open in a sandboxed frame.

In **Settings**:

- **Colour theme** picks Night sea, Parchment, Kraken deep or Sunset.
- **Views** switches off any tab you don't want.
- **Use sample data** fills every view with a made-up fleet, for demos or before your first mate has any work.
  Answers to sample decisions stay in the app.

## 6b. Desktop app

`jacksparrow/desktop` is an Electron app that opens with an animated splash, starts the gateway for you, and closes it when you quit.
It needs [Node.js](https://nodejs.org/) 20 or newer.

```sh
cd jacksparrow/desktop
npm install
npm start
```

**Settings → App window** switches between **Desktop**, a full-size window, and **Mobile-like**, a 440 × 760 phone-shaped window (the size Instinctual opens at).
If your Python is not `python3` on the path, start it with `JACKSPARROW_PYTHON=/path/to/python npm start`; `FM_HOME` and `JACKSPARROW_PORT` pass through too.
The gateway's output goes to `gateway.log` in the app's data folder.
`npm run dist` builds an installable app with electron-builder; on macOS it asks for microphone access on first launch.

## 7. Keep it running

On macOS, a launchd agent can start the gateway at login and restart it if it stops; on Linux, a systemd user service does the same.
Point either at `python3 -m jacksparrow` with the repository as its working directory and `FM_HOME` set if your firstmate home lives elsewhere.

## 8. Troubleshooting

- **"Mic is off" never changes, or the browser never asks for the microphone:** open the app on `localhost` or over HTTPS, and allow the microphone in the browser's site settings.
- **It answers itself, or keeps stopping:** wear headphones; laptop speakers leak the voice back into the microphone.
- **"first mate offline" in the tally:** the first mate session is not running or its supervision is down; orders are still saved and picked up when it starts.
- **Duplex is greyed out:** add an OpenAI key; full duplex is never available in `--mock` mode.
- **Local is greyed out:** install the local engines and download a Whisper model on the Local tab.
- **A download fails:** the message names the reason; Whisper models come from huggingface.co and Kokoro files from github.com, so both must be reachable.
- **A test drive fails:** the message is the provider's own reason, such as an invalid key or missing billing.
- **Run the offline checks:** `bash tests/jacksparrow.test.sh`.

## Known limits

- Jacksparrow has been checked with scripted speech, real API error responses, a real Kokoro download and synthesis, and the desktop app booting headlessly, but not yet with live keys or a real Whisper model; your first session is the first full live run.
  Report anything that misbehaves with the gateway's terminal output.
- GPT-Live support follows OpenAI's published client-delegation events; turn boundaries in the thread are inferred from its transcripts.
- There is no wake word and no speaker check yet, so in a shared room the front desk decides from your words whether you were talking to it.
