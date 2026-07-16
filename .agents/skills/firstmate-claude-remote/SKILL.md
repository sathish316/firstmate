---
name: firstmate-claude-remote
description: Start the LAN mobile bridge for the running Claude Code session and give the captain the connect info. Use when the captain invokes /firstmate-claude-remote or asks to drive this Claude session from their phone. Starts bin/fm-remote-bridge.sh in the background targeting the current session, then relays the LAN URL and secret code so the captain can open the PWA on a phone on the same Wi-Fi and dictate or type commands.
user-invocable: true
metadata:
  internal: true
---

# firstmate-claude-remote

Start the mobile remote bridge for the live Claude Code session and hand the captain the connect details.
The bridge streams this session's transcript to a phone and injects the phone's commands back into it.
The full reference - security, mic, keep-awake, troubleshooting, Codex differences - lives in `docs/remote-bridge.md`; this skill only starts it and relays the banner.

## Do this

1. Start the bridge in the background, targeting the current session, and capture its banner:

   ```sh
   mkdir -p "$FM_HOME/state/remote-bridge"
   LOG="$FM_HOME/state/remote-bridge/claude.log"
   nohup bin/fm-remote-bridge.sh --agent claude > "$LOG" 2>&1 &
   sleep 2
   cat "$LOG"
   ```

   Run it from the captain's session pane so the default injection target and transcript resolve to this session.
   The bridge keeps running after the turn ends; it is a server the captain wants up unattended.

2. If the banner printed a URL and secret code, relay them to the captain in plain terms: the `https://...` URL to open on a phone on the same Wi-Fi, the secret code, and the one-time setup - accept the certificate if it is self-signed, then grant microphone permission to dictate.
   Note that `caffeinate` keep-awake is already holding the laptop awake while the bridge runs.

3. If the banner reported a blocker instead (missing `node`, no TLS tool, no transcript found), relay that plainly and point at `docs/remote-bridge.md` for the fix; do not guess a workaround.

## Notes

- Prerequisites and the full option list are in `docs/remote-bridge.md` and `bin/fm-remote-bridge.sh --help`.
- To stop the bridge later, the captain kills the printed bridge process; `caffeinate` releases automatically when it exits.
- For a Codex session instead of Claude, use `/firstmate-codex-remote`.
