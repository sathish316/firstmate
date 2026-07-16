# Mobile remote bridge

Drive a live Claude Code or Codex session from a phone on the same Wi-Fi/LAN.
This is the implementation of Option A from the `mobile-bridge-m7` design report (`data/mobile-bridge-m7/report.md`), the authoritative specification for why it is built this way.
The captain starts it with the `/firstmate-claude-remote` or `/firstmate-codex-remote` skill; this doc is the reference those skills point at.

## What it is

A small local bridge server, launched by `bin/fm-remote-bridge.sh`, that:

- streams the session's append-only JSONL transcript to the phone over a WebSocket (assistant text, dimmed thinking, compact tool lines);
- injects a command typed or dictated on the phone back into the live session through `bin/fm-send.sh` (the same verified type-once-then-retry-Enter submit core firstmate uses);
- serves an installable PWA (`web/remote/`) over HTTPS, secured by a per-home pairing token;
- binds to a single LAN IP (or `127.0.0.1`), never `0.0.0.0`, and never touches the public internet.

Speech-to-text runs on-device in the browser: a Web Worker loads transformers.js Whisper (`onnx-community/whisper-base`), so dictated audio never leaves the phone.
It falls back to the browser Web Speech API and finally to text-only if the on-device model cannot load.

The two seams it couples to - the transcript path/format and the `fm-send.sh` injection - are the ones the report verified.
Pure logic (transcript parsing, injection argv, WebSocket framing) lives in `bin/fm-remote-lib.mjs` and is unit-tested by `tests/fm-remote-bridge.test.sh`; `bin/fm-remote-bridge.mjs` is the network wiring over it.

## Prerequisites

- `node` (uses only the standard library; no `npm install`).
- A TLS cert: `mkcert` if installed (locally trusted, no phone warning), otherwise `openssl` produces a self-signed cert the phone accepts once.
- The phone and laptop on the same LAN.
- First dictation needs internet once to fetch the ~120 MB Whisper model; it is cached and works offline on the LAN afterwards.

## Running it

The skills run this for the captain; the underlying command is:

```sh
FM_HOME=<home> bin/fm-remote-bridge.sh --agent claude    # or --agent codex
```

By default it targets the current tmux pane (the session it is launched from) and auto-resolves that session's transcript.
Useful options (see the script's `--help` for the full list):

- `--target <t>` - injection target: a task id, `session:window`, or `%pane`.
- `--transcript <path>` - stream a specific session JSONL instead of auto-resolving.
- `--port <n>` - HTTPS port (default 8787).
- `--host <ip>` - bind address (default: detected LAN IP).
- `--no-caffeinate` - do not start the keep-awake assertion.
- `--print-only` - print the connect banner and exit without starting the server.

On start it prints a connect banner: the `https://<lan-ip>:<port>/?token=<code>` URL, the secret code, the TLS kind, and the injection target.
If `qrencode` is installed it also prints a scannable QR of that URL.

## On the phone

1. Open the printed URL (or scan the QR).
2. If the cert is self-signed (openssl), accept the certificate warning once. With `mkcert` and its root CA installed on the phone, there is no warning.
3. The token in the URL pairs the phone automatically; if you typed the bare URL, enter the secret code.
4. Tap the microphone to dictate, granting microphone permission when asked. The mic needs the HTTPS secure context the bridge already provides.
5. Transcribed text lands in the command box for review; tap Send to inject it. Dictation is never auto-sent, so a mis-hearing cannot fire a command.

The command box always works without the mic.
"Add to Home Screen" installs it as a standalone app.

## Keep-awake

For an unattended session, keep the laptop awake with the built-in `caffeinate` (the report's default).
The launcher starts `caffeinate -is -w <bridge-pid>` unless `--no-caffeinate` is passed, so the assertion is held only while the bridge runs and auto-releases when it stops.
`-i` prevents idle sleep and lets the display sleep to save power; `-s` also holds the system awake through a closed lid, but only on AC.
Use Amphetamine only for the lid-closed-on-battery case, which `caffeinate` cannot cover (report section 4.3).
Verify the assertion with `pmset -g assertions | grep -i caffeinate`.

## Security posture

- The pairing token gates every WebSocket connection; it is generated once from a CSPRNG and cached `0700` under `$FM_HOME/state/remote-bridge/`.
- TLS gives the phone a genuine secure context (also required by the mic and the WASM model) and encrypts the LAN channel.
- The bridge binds to the LAN interface only; do not port-forward or expose it beyond the LAN.
- Injected commands are constrained to a single line with no embedded control characters, so a dictation glitch cannot smuggle a second command.
- Keep the X-mode discipline: reversible actions from the phone are fine; destructive, irreversible, or security-sensitive actions still deserve a trusted-channel confirmation.

## Codex differences

The Codex variant streams Codex's own rollout transcript (`~/.codex/sessions/<YYYY>/<MM>/<DD>/rollout-*.jsonl`), whose assistant turns are `response_item` messages with `output_text` content, rather than Claude's `~/.claude/projects/<cwd-slug>/<sessionId>.jsonl`.
Injection is identical (`fm-send.sh` into the Codex pane).
The Claude transcript path/format is the one the report verified in depth; the Codex parser is grounded in a sample rollout file but the captain should confirm streaming against a live Codex session on first use.

## Limitations to verify on first real use

- Transcript rendering follows the newest session file and re-resolves on a short interval to catch a session rollover; a rewind/branch in Claude Code is rendered as appended text, not a tree.
- The Whisper model download needs one-time internet; serving the model from the bridge for a fully offline first run is a documented future enhancement (report section 5.1).
- Dictation is push-to-talk (tap to start, tap to transcribe the clip), not live streaming; a streaming engine (Moonshine/Vosk) is the enhancement for live partials (report section 5).
