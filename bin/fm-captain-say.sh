#!/usr/bin/env bash
# fm-captain-say.sh - the first mate's outbound voice: queue a captain-facing
# message for Jacksparrow to show and speak.
#
# The first mate already talks to the captain in its own chat. This is the
# second channel for a captain who is away from that terminal and listening
# through Jacksparrow (jacksparrow/ in this repository). It writes one JSON
# record per message under state/captain-outbox/; the gateway reads new records
# in name order, shows the full text and speaks either the text or the short
# spoken line, depending on the captain's voice setting.
#
# It never wakes firstmate, never touches the backlog, and makes no network
# call. Writing a record with no gateway running is harmless: the records are
# small, and a gateway that starts later skips history and speaks only what
# arrives after it started.
#
# Usage:
#   fm-captain-say.sh [--priority decision|outcome|fyi] [--spoken <short line>]
#                     [--url <link>] [--] <text>...
#   fm-captain-say.sh [options] -          (text from stdin)
#
# --priority  decision: the captain's word is needed (spoken first).
#             outcome:  something finished or failed (default).
#             fyi:      useful but not urgent (batched when several arrive).
# --spoken    an optional one-sentence version for speech; without it the
#             gateway speaks the text or its own summary of it.
# --url       an optional link shown on screen (never read aloud).
#
# Prints the record id on success. Exit 2 on a usage error.
#
# Environment:
#   FM_HOME   operational home whose state/ receives the record.
set -euo pipefail

usage() { sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; }

priority="outcome"
spoken=""
url=""
while [ $# -gt 0 ]; do
  case "$1" in
    --priority)
      [ $# -ge 2 ] || { echo "fm-captain-say: --priority needs a value" >&2; exit 2; }
      priority="$2"; shift 2 ;;
    --spoken)
      [ $# -ge 2 ] || { echo "fm-captain-say: --spoken needs a value" >&2; exit 2; }
      spoken="$2"; shift 2 ;;
    --url)
      [ $# -ge 2 ] || { echo "fm-captain-say: --url needs a value" >&2; exit 2; }
      url="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    *) break ;;
  esac
done

case "$priority" in
  decision|outcome|fyi) ;;
  *) echo "fm-captain-say: unknown priority '$priority' (decision, outcome or fyi)" >&2; exit 2 ;;
esac

if [ "${1:-}" = "-" ] && [ $# -eq 1 ]; then
  text="$(cat)"
else
  text="$*"
fi
if [ -z "${text//[[:space:]]/}" ]; then
  echo "fm-captain-say: refusing an empty message" >&2
  exit 2
fi

home="${FM_HOME:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
outbox="$home/state/captain-outbox"
mkdir -p "$outbox"

# python3 is already a firstmate requirement; it gives safe JSON escaping and a
# nanosecond, collision-resistant name that sorts in arrival order.
FM_SAY_TEXT="$text" FM_SAY_SPOKEN="$spoken" FM_SAY_URL="$url" \
FM_SAY_PRIORITY="$priority" FM_SAY_OUTBOX="$outbox" python3 - <<'PY'
import json, os, secrets, time
outbox = os.environ["FM_SAY_OUTBOX"]
name = "{:020d}-{}".format(time.time_ns(), secrets.token_hex(3))
record = {
    "schema": "fm-captain-say.v1",
    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "priority": os.environ["FM_SAY_PRIORITY"],
    "text": os.environ["FM_SAY_TEXT"].strip(),
}
if os.environ["FM_SAY_SPOKEN"].strip():
    record["spoken"] = os.environ["FM_SAY_SPOKEN"].strip()
if os.environ["FM_SAY_URL"].strip():
    record["url"] = os.environ["FM_SAY_URL"].strip()
tmp = os.path.join(outbox, "." + name + ".tmp")
with open(tmp, "w", encoding="utf-8") as handle:
    json.dump(record, handle)
os.replace(tmp, os.path.join(outbox, name + ".json"))
print(name)
PY
