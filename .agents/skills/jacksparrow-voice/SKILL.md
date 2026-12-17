---
name: jacksparrow-voice
description: Load at session start when this home has a state/jacksparrow/ directory (the captain uses the Jacksparrow voice app), and in such a home before sending any captain-facing outcome, decision request, failure or credential need, and before handling an inbox note whose request id starts with jacksparrow-.
user-invocable: false
metadata:
  internal: true
---

# Jacksparrow voice channel

Jacksparrow (`jacksparrow/` in this repository) is the captain's voice and text app.
It reads firstmate's records and speaks to the captain; it never changes a project.
The captain may be listening on headphones away from this terminal, so in a home with `state/jacksparrow/` the chat in this session is no longer the only place captain-facing news must reach.

## Mirror captain-facing messages

Whenever section 9 of `AGENTS.md` says to reach the captain, also run:

```sh
bin/fm-captain-say.sh --priority <decision|outcome|fyi> [--spoken "<one short sentence>"] [--url <PR or report URL>] -- "<the same message>"
```

- `decision` when the captain's word is needed (review, approval, merge, design pick), `outcome` for finished work, failures and blockers, `fyi` for anything else worth hearing.
- The message text follows the same captain etiquette as chat: outcomes and consequences, no internal mechanics.
- `--spoken` is optional; give it when the message is long, so the spoken version is yours rather than a summary.
- Put the full PR URL in `--url`, never inside `--spoken`.
- Do not mirror no-op replies (`Captain, shipshape.`), routine progress, or anything section 9 says not to surface.

## Voice notes

A note whose request id starts with `jacksparrow-` came from the voice app.
Handle it like any captain inbox note, and always publish a reply with `bin/fm-inbox.sh reply <id>`: Jacksparrow speaks that reply, so keep it to one or two plain sentences that state what happened or what was dispatched.

A note headed "Answer to the open decision <id>" carries the captain's confirmed answer to that held decision, given by voice after a read-back or by a tap in the app.
Record it through `captain-hold-lifecycle` exactly as if the captain had typed it, and act on it within the same authority rules; a destructive, irreversible or security-sensitive action still needs the captain's explicit word in this session.
