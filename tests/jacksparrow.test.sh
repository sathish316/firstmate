#!/usr/bin/env bash
# tests/jacksparrow.test.sh - the Jacksparrow voice gateway's contract with a
# firstmate home, all offline.
#
# What matters here is behavior a captain relies on without watching: the first
# mate's outbound messages reach the app exactly once, work and spoken decisions
# reach the first mate only through fm-inbox.sh, a spoken decision cannot be
# confirmed in the same turn it was read back, destructive decisions are refused
# by voice, brief speech keeps the question being asked, and the gateway (in
# --mock mode, no network) turns a typed order into a queued note and a spoken
# first-mate alert into a brief reply. The live speech providers are exercised
# from the app's Settings page, not here.
set -u

# shellcheck source=tests/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

command -v python3 >/dev/null 2>&1 || { echo "skip: python3 not found"; exit 0; }

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
TMP_ROOT=$(fm_test_tmproot jacksparrow)

new_home() {
  local home="$TMP_ROOT/$1"
  mkdir -p "$home/state" "$home/data" "$home/config" "$home/projects/web"
  cat > "$home/data/backlog.md" <<'EOF'
# Backlog

## In flight
- [ ] web-merge-42 - Merge the flaky login fix (repo: web) (kind: captain) (priority: 0)
- [ ] web-drop-old - Discard the abandoned migration branch (repo: web) (kind: captain)
EOF
  printf '%s\n' "$home"
}

py() {  # <home> <python source on stdin>
  FM_HOME="$1" JS_ROOT="$ROOT" python3 -I -c "import sys; sys.path.insert(0, '$ROOT'); exec(sys.stdin.read())"
}

test_outbox_reaches_the_app_once() {
  local home out
  home=$(new_home outbox)
  py "$home" <<'PY' || fail "bridge did not start its cursors"
import os
from jacksparrow.bridge import Bridge
Bridge(os.environ["FM_HOME"]).start_cursors()
PY
  FM_HOME="$home" "$ROOT/bin/fm-captain-say.sh" --priority decision --spoken "Merge forty-two?" \
    --url https://github.com/x/web/pull/42 -- "Pull request 42 is green." >/dev/null ||
    fail "fm-captain-say.sh refused a valid message"
  out=$(py "$home" <<'PY'
import os, json
from jacksparrow.bridge import Bridge
b = Bridge(os.environ["FM_HOME"])
print(json.dumps([b.new_alerts(), b.new_alerts()]))
PY
)
  printf '%s' "$out" | python3 -c '
import json, sys
first, second = json.load(sys.stdin)
assert len(first) == 1 and first[0]["priority"] == "decision", first
assert first[0]["spoken"] == "Merge forty-two?" and first[0]["url"].endswith("/42"), first
assert second == [], second
' || fail "an outbox message was not delivered exactly once: $out"
  if FM_HOME="$home" "$ROOT/bin/fm-captain-say.sh" -- "   " 2>/dev/null; then
    fail "fm-captain-say.sh accepted an empty message"
  fi
  if FM_HOME="$home" "$ROOT/bin/fm-captain-say.sh" --priority urgent -- "x" 2>/dev/null; then
    fail "fm-captain-say.sh accepted an unknown priority"
  fi
  pass "first-mate outbox messages reach the app exactly once and bad input is refused"
}

test_work_goes_through_the_inbox() {
  local home
  home=$(new_home inbox)
  py "$home" <<'PY' || fail "a handed-over order did not become a pending inbox note"
import os, json, subprocess
from jacksparrow.bridge import Bridge
b = Bridge(os.environ["FM_HOME"])
b.start_cursors()
out = b.hand_over("fix the flaky login test", "web")
assert out["queued"] and out["note_id"], out
receipts = json.loads(subprocess.run([os.path.join(os.environ["JS_ROOT"], "bin", "fm-inbox.sh"), "receipts"],
    capture_output=True, text=True, check=True).stdout)
note = receipts["pending"][0]
assert note["request_id"].startswith("jacksparrow-"), note
assert "fix the flaky login test" in note["body"], note
subprocess.run([os.path.join(os.environ["JS_ROOT"], "bin", "fm-inbox.sh"), "reply", note["id"], "Dispatched."],
    check=True, capture_output=True)
replies = b.new_replies()
assert [r["text"] for r in replies] == ["Dispatched."], replies
assert b.new_replies() == []
PY
  pass "orders become fm-inbox notes and the first mate's replies are read once"
}

test_spoken_decisions_need_a_later_yes() {
  local home
  home=$(new_home decisions)
  py "$home" <<'PY' || fail "the read-back gate let a spoken decision through early"
import os, json, subprocess
from jacksparrow.bridge import Bridge
from jacksparrow.frontdesk import ToolBox
from jacksparrow.policy import Confirmations
b = Bridge(os.environ["FM_HOME"]); b.start_cursors()
tools = ToolBox(b, Confirmations())
first = tools.run("answer_decision", {"decision_id": "web-merge-42", "answer": "approve", "confirmed": False}, 1)
assert "read_back" in first, first
same_turn = tools.run("answer_decision", {"decision_id": "web-merge-42", "answer": "approve", "confirmed": True}, 1)
assert "refused" in same_turn, same_turn
other = tools.run("answer_decision", {"decision_id": "web-merge-42", "answer": "reject", "confirmed": True}, 2)
assert "refused" in other, other
pending = json.loads(subprocess.run([os.path.join(os.environ["JS_ROOT"], "bin", "fm-inbox.sh"), "receipts"],
    capture_output=True, text=True, check=True).stdout)["pending"]
assert pending == [], pending
tools.run("answer_decision", {"decision_id": "web-merge-42", "answer": "approve", "confirmed": False}, 3)
later = tools.run("answer_decision", {"decision_id": "web-merge-42", "answer": "approve", "confirmed": True}, 4)
assert later.get("passed_to_first_mate"), later
pending = json.loads(subprocess.run([os.path.join(os.environ["JS_ROOT"], "bin", "fm-inbox.sh"), "receipts"],
    capture_output=True, text=True, check=True).stdout)["pending"]
assert len(pending) == 1 and "web-merge-42" in pending[0]["body"], pending
risky = tools.run("answer_decision", {"decision_id": "web-drop-old", "answer": "approve", "confirmed": False}, 5)
assert risky.get("needs_screen"), risky
PY
  pass "a spoken decision is confirmed only in a later turn and destructive ones need the screen"
}

test_brief_speech_keeps_the_question() {
  python3 -I -c "
import sys; sys.path.insert(0, '$ROOT')
from jacksparrow.policy import heuristic_brief, speakable, needs_summary
text = ('I dispatched a worker to fix the flaky login test. It reproduced the race and patched it. '
        'The PR https://github.com/x/web/pull/42 is green with low risk. I also tidied two log lines. Shall I merge it?')
brief = heuristic_brief(text)
assert brief.endswith('Shall I merge it?'), brief
assert 'http' not in brief and 'pull request 42' in brief.lower(), brief
assert needs_summary(text, 'brief') and not needs_summary(text, 'full')
assert speakable('run \`npm test\` then see https://example.com') == 'Run npm test then see the link on screen'
" || fail "brief speech dropped the question or read a link aloud"
  pass "brief speech keeps the question and never reads links or code aloud"
}

test_gateway_mock_round_trip() {
  local home port pid out
  python3 -c "import aiohttp" 2>/dev/null || { pass "gateway round trip skipped: aiohttp not installed"; return; }
  home=$(new_home gateway)
  port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
  (cd "$ROOT" && FM_HOME="$home" exec python3 -m jacksparrow --mock --port "$port") >"$TMP_ROOT/gw.log" 2>&1 &
  pid=$!
  out=$(FM_HOME="$home" JS_PORT="$port" python3 - "$ROOT" <<'PY'
import asyncio, json, os, subprocess, sys, aiohttp
root = sys.argv[1]
async def main():
    url = "http://127.0.0.1:%s" % os.environ["JS_PORT"]
    async with aiohttp.ClientSession() as http:
        for _ in range(50):
            try:
                await http.get(url + "/"); break
            except aiohttp.ClientError:
                await asyncio.sleep(0.1)
        async with http.ws_connect(url + "/ws") as ws:
            await ws.send_json({"t": "hello"})
            await ws.send_json({"t": "settings", "voice_mode": "brief"})
            await ws.send_json({"t": "text", "text": "fix the flaky login test in web"})
            await asyncio.sleep(1.0)
            subprocess.run([os.path.join(root, "bin", "fm-captain-say.sh"), "--priority", "decision", "--",
                "The login fix is done. The worker patched a cache race. Pull request 42 is green with low risk. "
                "I also renamed two helpers. Shall I merge it?"], check=True, capture_output=True)
            seen = []
            try:
                while True:
                    m = await asyncio.wait_for(ws.receive(), 4)
                    if m.type == aiohttp.WSMsgType.TEXT:
                        seen.append(json.loads(m.data))
            except asyncio.TimeoutError:
                pass
    print(json.dumps(seen))
asyncio.run(main())
PY
)
  kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
  printf '%s' "$out" | python3 -c '
import json, sys
events = json.load(sys.stdin)
says = [e["text"] for e in events if e["t"] == "say"]
assert any("first mate" in s for s in says), says
firstmate = [e for e in events if e["t"] == "end" and e.get("brief")]
assert firstmate and firstmate[0]["spoken"].endswith("Shall I merge it?"), firstmate
assert "renamed" not in firstmate[0]["spoken"], firstmate
' || fail "the mock gateway round trip went wrong: $(tail -5 "$TMP_ROOT/gw.log")"
  [ -n "$(ls "$home/state/inbox/"*.note 2>/dev/null)" ] || fail "the typed order was not queued as an inbox note"
  pass "the mock gateway queues a typed order and speaks a brief first-mate alert"
}

fm_test_run \
  test_outbox_reaches_the_app_once \
  test_work_goes_through_the_inbox \
  test_spoken_decisions_need_a_later_yes \
  test_brief_speech_keeps_the_question \
  test_gateway_mock_round_trip
