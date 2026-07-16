---
name: firstmate-codex-remote
description: Start the LAN mobile bridge for the running Codex session and give the captain the connect info. Use when the captain invokes /firstmate-codex-remote or asks to drive this Codex session from their phone. Starts bin/fm-remote-bridge.sh in the background targeting the current session's Codex transcript, then relays the LAN URL and secret code so the captain can open the PWA on a phone on the same Wi-Fi and dictate or type commands.
user-invocable: true
metadata:
  internal: true
---

# firstmate-codex-remote

Start the mobile remote bridge for the live Codex session and hand the captain the connect details.
This is the Codex counterpart of `/firstmate-claude-remote`: same bridge and PWA, but it streams Codex's own rollout transcript (`~/.codex/sessions/.../rollout-*.jsonl`) instead of Claude's.
The full reference - security, mic, keep-awake, troubleshooting, Codex differences - lives in `docs/remote-bridge.md`; this skill only starts it and relays the banner.

## Do this

1. Start the bridge in the background, targeting the current session, and capture its banner:

   ```sh
   mkdir -p "$FM_HOME/state/remote-bridge"
   LOG="$FM_HOME/state/remote-bridge/codex.log"
   nohup bin/fm-remote-bridge.sh --agent codex > "$LOG" 2>&1 &
   sleep 2
   cat "$LOG"
   ```

   Run it from the captain's Codex session pane so the injection target and transcript resolve to this session.
   If auto-resolution picks the wrong rollout file, pass `--transcript <path>` to the exact session JSONL.
   The bridge keeps running after the turn ends; it is a server the captain wants up unattended.

2. If the banner printed a URL and secret code, relay them to the captain in plain terms: the `https://...` URL to open on a phone on the same Wi-Fi, the secret code, and the one-time setup - accept the certificate if it is self-signed, then grant microphone permission to dictate.
   Note that `caffeinate` keep-awake is already holding the laptop awake while the bridge runs.

3. If the banner reported a blocker instead (missing `node`, no TLS tool, no Codex transcript found), relay that plainly and point at `docs/remote-bridge.md` for the fix; do not guess a workaround.

## Notes

- The Codex transcript format is grounded in a sample rollout but less deeply verified than Claude's; confirm streaming against a live Codex session on first use, per `docs/remote-bridge.md`.
- Prerequisites and the full option list are in `docs/remote-bridge.md` and `bin/fm-remote-bridge.sh --help`.
- For a Claude Code session instead of Codex, use `/firstmate-claude-remote`.
