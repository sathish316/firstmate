# Jacksparrow architecture

Jacksparrow is a voice and text front end that sits beside firstmate.
It turns the captain's speech into orders for the first mate, and the first mate's replies and alerts back into speech, without becoming a second first mate.
Setup, models and keys are in [SETUP.md](SETUP.md); firstmate's own architecture is in [docs/architecture.md](docs/architecture.md).

## The shape

```
 phone or laptop browser                 the gateway (python3 -m jacksparrow)          firstmate home
 ---------------------------             -------------------------------------         ---------------------------
 jacksparrow/ui                          jacksparrow/server.py                         AGENTS.md first mate
  mic: one tap, open mic,   --PCM-->      one engine per app window:                   (Claude Code, Pi, Grok...)
  echo cancellation, local                 TTS/STT  (cascade.py)                            |
  voice gate                               full duplex (gptlive.py)                         v
  speaker               <--PCM---          shared front-desk brain (frontdesk.py)   --> bin/fm-inbox.sh note
  thread, decision cards <--events--       rules (policy.py)                        <-- bin/fm-inbox.sh receipts (replies)
  settings: keys, tests  --HTTP-->         bridge (bridge.py), admin (admin.py)    <-- state/captain-outbox/ (fm-captain-say.sh)
                                                                                     <-- fm_voice_records.py (status, read scope)
```

The gateway is one ordinary process per firstmate home.
It is not a Claude session, it never edits a project, and it never touches firstmate's backlog or decision records directly.

## Components

| File | Owns |
| --- | --- |
| `jacksparrow/config.py` | Settings: keys from the environment or the home's `.env`, choices from `config/jacksparrow-*`, which engines are available |
| `jacksparrow/bridge.py` | The only door into firstmate: status, handing over work, passing on decision answers, reading replies and outbox alerts, persistent cursors |
| `jacksparrow/policy.py` | Deterministic rules: speakable text, sentence streaming, brief summaries, the read-back gate, announcement order |
| `jacksparrow/frontdesk.py` | The front-desk brain (Claude Haiku with tools) and its scripted stand-in for `--mock` |
| `jacksparrow/engine.py` | What both engines share: the event vocabulary, voice modes, showing first-mate news |
| `jacksparrow/cascade.py` | TTS/STT engine: Deepgram Flux in, Claude Haiku, ElevenLabs out, barge-in |
| `jacksparrow/speech.py` | Deepgram Flux streaming client and ElevenLabs streaming synthesis |
| `jacksparrow/local.py` | Local engine: energy-gated turns transcribed by Whisper, Kokoro synthesis |
| `jacksparrow/local_catalog.py` | Local model catalog, refresh from faster-whisper, Hugging Face and GitHub, downloads |
| `jacksparrow/echo.py` | Echo avoidance: the echo filter, the Eagle voice gate and voice enrollment |
| `jacksparrow/gptlive.py` | Full duplex engine: GPT-Live session, client delegation, idle pause |
| `jacksparrow/server.py` | HTTP and WebSocket server, sessions, engine switching, polling firstmate |
| `jacksparrow/admin.py` | Settings-page endpoints: save keys, test-drive models, list and pick voices |
| `jacksparrow/artifacts.py` | The Specs index: published records, per-skill patterns and investigation reports |
| `bin/fm-artifact-publish.sh` | Lets a skill record a finished spec or artifact for the Specs tab |
| `jacksparrow/activity.py` | The activity model for the views, live from firstmate's records or a sample fleet |
| `jacksparrow/ui/` | The app: `index.html` (layout and theme), `app.js` (deck, voice, demo mode) and `settings.js` (mode tabs, keys, local models, echo avoidance, window mode) |
| `jacksparrow/desktop/` | Electron shell: splash, starting and stopping the gateway, Desktop and Mobile-like windows |
| `bin/fm-captain-say.sh` | The first mate's outbound channel: one JSON record per message in `state/captain-outbox/` |
| `.agents/skills/jacksparrow-voice/` | Tells a first mate when to use that channel and how to treat voice notes |
| `tests/jacksparrow.test.sh` | The offline contract (see the last section) |

## One brain, three engines

Every engine uses the same front desk, so the same tools, read scope and safety rules apply whichever voice is talking.

The front desk is Claude Haiku with six tools: `get_fleet_status`, `list_decisions`, `list_projects`, `hand_over`, `answer_decision` and `stay_silent`.
Its prompt makes it a relay that never claims to have done the work; real work always becomes a firstmate inbox note in the captain's own words.

**TTS/STT engine.**
The browser streams 16 kHz PCM only around speech.
Deepgram Flux transcribes and emits turn events; `EndOfTurn` sends the transcript to the front desk, whose streamed reply is cut into sentences and spoken by ElevenLabs as 24 kHz PCM, so audio starts before the reply ends.
`StartOfTurn` while audio is playing is a barge-in: queued speech is dropped, synthesis is cancelled, the browser flushes playback, and the interrupted reply is marked `[interrupted]` in the conversation so the model knows what was actually heard.
Without a Deepgram key the browser's speech recognizer sends final transcripts instead; without an ElevenLabs key the browser's voice speaks.

**Local engine.**
It is the TTS/STT engine with on-machine stand-ins.
`LocalSTT` cuts the open microphone into turns by voice energy (a turn starts after 200 ms of voice and ends after a configurable silence) and emits the same `StartOfTurn` and `EndOfTurn` events as Flux, transcribing each finished turn with faster-whisper.
`LocalTTS` speaks each sentence with kokoro-onnx at 24 kHz.
Models live under `state/jacksparrow/models/`; the catalog of what can be downloaded is refreshed from the installed faster-whisper, Hugging Face and the kokoro-onnx GitHub releases, and cached in `state/jacksparrow/catalog.json`.

**Full duplex engine.**
GPT-Live holds the whole spoken conversation and handles interruptions itself.
It runs in client delegation mode: when it decides something needs doing it sends `session.delegation.created`, the engine passes the captain's words since the last hand-off to the front desk, and returns the answer with `session.commentary.append` for GPT-Live to say.
Typed messages are answered by the front desk directly and shared with GPT-Live as context.
Because GPT-Live bills per connected minute, the session closes after an idle spell and reopens on the next speech, with audio buffered meanwhile.

## Talking back

The first mate reaches the captain through two existing-style records, read every two seconds:

- **Replies** to voice notes, published with `bin/fm-inbox.sh reply` and read through `receipts --after <cursor>`.
- **Alerts** the first mate starts itself, written with `bin/fm-captain-say.sh` (priority `decision`, `outcome` or `fyi`, optional spoken line and URL).

Both cursors are saved in `state/jacksparrow/cursors.json`; a first run starts at "now", so history is never read aloud.
News is ordered decisions first, several FYIs are batched into one line, and nothing is spoken while the captain is mid-turn.
Every open app window shows the news; only the window used most recently speaks it.

## How much is spoken

The captain picks **Speak all**, **Brief** or **Silent** in the app.
The screen always shows the full text.
In Brief, a first-mate message longer than about two sentences is spoken as a summary: the first-mate's own `--spoken` line if given, otherwise a short Claude Haiku summary, otherwise a rule-based one that keeps the first sentence, the most significant ones, and always the question being asked.
Links, code and paths are never read aloud; a pull-request link is spoken as "pull request 42".

## Activity views

`jacksparrow/activity.py` builds one normalized model (tasks, log, decisions, pull requests, workers, projects, usage) from firstmate's read-only surfaces: `bin/fm-fleet-snapshot.sh --json`, each task's status log and the captain outbox.
`/api/activity` serves it, or a made-up sample fleet when sample data is on; `/api/activity/peek` returns a worker's terminal tail through `bin/fm-peek.sh`.
In the app, `ui/views.js` owns the tab bar, polling and the shared helpers, and each view is one file under `ui/views/` that registers itself; Settings can switch any view off, and themes are CSS variable sets chosen in Settings.
Decision taps from the Decisions view take the same path as the deck's decision cards; a sample decision is never sent to the first mate.

## Specs and artifacts

`jacksparrow/artifacts.py` indexes documents by producing skill from three read-only sources: records written by `bin/fm-artifact-publish.sh` under `state/artifacts/`, glob patterns per skill in `config/jacksparrow-artifacts.json`, and investigation reports under `data/<id>/report.md`.
`/api/artifacts` lists them and `/api/artifacts/doc` returns one, only if it is in the index and resolves inside the home, capped at 2 MB.
The Specs view renders markdown with a built-in renderer that escapes everything before adding a small safe subset of markup, and frames HTML artifacts with `sandbox="allow-scripts"` and no same-origin access.

## Echo avoidance

Off by default and saved with the app's settings.
When on, the gateway keeps the app's recent spoken words, and a transcript that mostly repeats them is ignored both as a barge-in and as a new turn; barge-in words such as "stop" always count.
Local turns start without words, so while the app is talking such a turn waits for its transcript before it counts.
The browser also needs louder, longer speech to stream while the app is talking, and lets the gateway judge browser-recognizer speech heard during playback.
With a Picovoice AccessKey and an enrolled voice, each app window runs a voice gate on incoming audio before any engine sees it: audio that does not score as the captain's voice becomes silence, with a 400 ms look-ahead so sentence starts survive.
The enrolled profile is stored with owner-only permissions in `state/jacksparrow/voice-profile.bin`.

## Desktop app

The Electron shell shows an original animated splash, starts `python3 -m jacksparrow` from the repository unless a gateway already answers on the port, and loads the gateway's page.
It grants the microphone only to that page, opens other links in the default browser, and stops a gateway it started when it quits.
The page reaches the window only through a preload bridge with two calls, get and set window mode: Desktop fills the screen's work area, Mobile-like is 440 × 760 with a minimum width of 360.

## Safety boundaries

- **Nothing changes a project.** The gateway's only writes into firstmate are inbox notes, its own `state/jacksparrow/` files, and (from the Settings page) the home's `.env` and `config/jacksparrow-voice-id`.
- **What a model hears is scoped.** Anything sent to a model goes through `fm_voice_records.fleet_status` and so honours `config/voice-read-scope` and `config/voice-read-deny`; the local screen uses the full scope with the deny list still applied.
- **Spoken decisions need a read-back and a later yes.** `answer_decision` first returns a read-back; the answer is passed on only when the same answer is confirmed in a later captain turn within two minutes. This is enforced in `policy.Confirmations`, not by the prompt.
- **Destructive decisions need the screen.** Decisions or answers that mention deleting, discarding, forcing, resetting, reverting or credentials are refused by voice. A tap on a decision card is explicit and goes straight through.
- **The first mate keeps authority.** A decision answer arrives as an inbox note; the first mate records it through its own captain-hold lifecycle and applies its usual merge and destructive-action rules.
- **Keys stay local.** They are saved with owner-only permissions in the gitignored `.env` and the app only ever sees whether a key is set.
- **Installs are explicit.** The local engines are installed or upgraded only when the captain taps the button, into the gateway's own Python, and models are downloaded only on request.
- **Network exposure is opt-in.** The gateway binds to loopback; binding elsewhere requires a token in the URL.

## Browser and gateway protocol

JSON text frames carry `{"t": kind, ...}`; binary frames carry audio.

- **App to gateway:** `hello`, `text`, `transcript` (browser recognizer), `mic`, `playback`, `barge`, `settings` (`engine`, `voice_mode`), `decide` (`id`, `answer`), and 16-bit mono PCM at the engine's input rate.
- **Gateway to app:** `hello`, `engine`, `settings`, `status`, `msg`, `delta`, `end` (with the spoken version), `say` (browser voice), `stop` (flush playback), `caption`, `turn`, `notice`, and PCM frames prefixed with a 4-byte little-endian sample rate.
- **Settings page (HTTP):** `GET /api/setup`, `POST /api/keys`, `POST /api/test/<provider>`, `GET /api/voices`, `POST /api/voice`, `GET /api/local`, `POST /api/local/{refresh,download,delete,install,test-voice,test-hearing}`, `POST /api/echo/{enroll,forget}`.
- **Settings messages over the WebSocket:** `settings` also carries `echo` (on or off) and `local` (Whisper and Kokoro models, voice, speed, language, end silence).

## Testing

`tests/jacksparrow.test.sh` runs offline and covers: outbox messages delivered exactly once and bad input refused; orders becoming inbox notes and replies read once; the later-turn read-back gate and destructive refusal; brief speech keeping the question and dropping links; and a `--mock` gateway round trip over the WebSocket.
Live providers are exercised from the Settings page's test drives.

## Next steps

- A local wake word ahead of the voice gate.
- Silero voice detection in place of the energy gates in the browser and in local mode.
- Push notifications to the phone when no app window is open.
- ElevenLabs' WebSocket input streaming, to keep prosody across sentences.
