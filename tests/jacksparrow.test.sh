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
from jacksparrow.policy import view_request
assert view_request('Show me the crew board.') == 'crew' and view_request('open decisions') == 'decisions'
assert view_request('fix the crew board') is None, 'an order that mentions a view is not navigation'
" || fail "brief speech dropped the question or read a link aloud"
  pass "brief speech keeps the question, never reads links aloud, and spoken view names navigate"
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

test_echo_filter_and_voice_gate() {
  python3 -I -c "
import sys, array; sys.path.insert(0, '$ROOT')
from jacksparrow.echo import EchoFilter, VoiceGate
now = [0.0]; clock = lambda: now[0]
f = EchoFilter(clock=clock)
f.spoke('Aye, captain. Two jobs in flight and one pull request ready for review.')
assert f.is_echo('two jobs in flight and one pull request')
assert not f.is_echo('fix the login test in the web project')
assert not f.is_echo('stop'), 'a barge-in word must always interrupt'
now[0] = 60.0
assert not f.is_echo('two jobs in flight and one pull request'), 'old speech must expire'
gate = VoiceGate(lambda s: 0.9 if max(abs(x) for x in s) > 1000 else 0.1, min_samples=4000,
                 lookahead_ms=400, clock=clock)
loud = array.array('h', [5000] * 1280).tobytes(); other = array.array('h', [300] * 1280).tobytes()
out = []
for i, chunk in enumerate([other] * 8 + [loud] * 10 + [other] * 30):
    now[0] = i * 0.08
    a = array.array('h'); a.frombytes(gate.process(chunk, 16000)); out.append(max(a) if a else None)
assert 5000 in out, 'the captain\\'s voice must pass'
assert out[-1] == 0, 'other audio must become silence once the captain stops'
" || fail "echo avoidance let the app's own voice through or blocked the captain"
  pass "the echo filter ignores the app's own words and the voice gate silences everyone else"
}

test_local_turns_are_transcribed() {
  python3 -I -c "
import sys, array, math, asyncio; sys.path.insert(0, '$ROOT')
import jacksparrow.local as L
class Seg:
    text = ' fix the login test '
class Model:
    def transcribe(self, samples, **kw): return [Seg()], None
L._MODELS['/stand-in'] = Model()
events = []
async def on(e): events.append((e['event'], e.get('transcript')))
async def main():
    stt = L.LocalSTT('/stand-in', 'en', on, end_silence_ms=400)
    quiet = array.array('h', [0] * 1280).tobytes()
    voice = array.array('h', [int(6000 * math.sin(i / 5)) for i in range(1280)]).tobytes()
    for c in [quiet] * 10 + [voice] * 15 + [quiet] * 10: await stt.send(c)
    await asyncio.sleep(0.3)
asyncio.run(main())
assert events == [('StartOfTurn', ''), ('EndOfTurn', 'fix the login test')], events
" || fail "local mode did not turn speech followed by silence into one transcribed turn"
  pass "local mode turns speech then silence into one transcribed turn"
}

test_activity_views_read_firstmate() {
  local home
  home=$(new_home activity)
  printf 'kind=ship\npr=https://github.com/x/web/pull/41\n' > "$home/state/web-merge-42.meta"
  printf 'working: opened the pull request\n' > "$home/state/web-merge-42.status"
  py "$home" <<'PY' || fail "the activity views did not read firstmate's records or the sample fleet"
import os
from jacksparrow.activity import Activity, sample
from jacksparrow.bridge import Bridge
from jacksparrow.server import VIEW_DEFAULTS, _apply_view_prefs
want = {"tasks", "log", "decisions", "prs", "workers", "projects", "usage"}
s = sample()
assert want <= set(s) and s["source"] == "sample" and s["decisions"] and s["prs"], s.keys()
live = Activity(os.environ["FM_HOME"], Bridge(os.environ["FM_HOME"])).live()
assert want <= set(live) and live["source"] == "live", live.keys()
ids = {t["id"] for t in live["tasks"]}
assert "web-merge-42" in ids or any(d["id"] == "web-merge-42" for d in live["decisions"]), live
assert any(p["url"].endswith("/41") for p in live["prs"]), live["prs"]
prefs = {"views": dict(VIEW_DEFAULTS), "sample_data": False, "theme": "night"}
_apply_view_prefs(prefs, {"views": {"usage": False, "bogus": False}, "sample_data": True, "theme": "neon"})
assert prefs["views"]["usage"] is False and "bogus" not in prefs["views"], prefs
assert prefs["sample_data"] is True and prefs["theme"] == "night", prefs
PY
  pass "activity views read firstmate's records or the sample fleet, and view settings ignore unknowns"
}

test_specs_are_grouped_by_skill() {
  local home doc
  home=$(new_home specs)
  mkdir -p "$home/projects/api/docs/architecture" "$home/data/web-race"
  printf '# Caching: architecture\n\nEdge cache.\n' > "$home/projects/api/docs/architecture/caching.md"
  printf '# Login race\n\nFound it.\n' > "$home/data/web-race/report.md"
  printf '<!doctype html><title>Contrast check</title><p>ok</p>' > "$home/projects/api/review.html"
  printf '{"architecture": ["projects/*/docs/architecture/*.md"]}' > "$home/config/jacksparrow-artifacts.json"
  FM_HOME="$home" "$ROOT/bin/fm-artifact-publish.sh" --skill design-review --project api -- "$home/projects/api/review.html" >/dev/null ||
    fail "fm-artifact-publish.sh refused a document inside the home"
  doc=$(mktemp "$TMP_ROOT/outside.XXXXXX")
  if FM_HOME="$home" "$ROOT/bin/fm-artifact-publish.sh" --skill x -- "$doc" 2>/dev/null; then
    fail "fm-artifact-publish.sh accepted a file outside the firstmate home"
  fi
  py "$home" <<'PY' || fail "specs were not grouped by skill or a document was served wrongly"
import os
from jacksparrow.artifacts import Artifacts, sample_index
a = Artifacts(os.environ["FM_HOME"])
idx = a.index()
by = {i["skill"]: i for i in idx["items"]}
assert set(by) == {"architecture", "investigations", "design-review"}, by
assert by["architecture"]["title"] == "Caching: architecture" and by["architecture"]["project"] == "api"
assert by["design-review"]["kind"] == "artifact" and by["investigations"]["kind"] == "report"
item, text = a.read(by["architecture"]["id"])
assert text.startswith("# Caching"), text
try:
    a.read("not-an-indexed-id"); raise SystemExit("served an unindexed document")
except KeyError:
    pass
assert {s["skill"] for s in sample_index()["skills"]} >= {"architecture", "implementation-spec"}
PY
  pass "specs and artifacts are grouped by skill and only indexed documents inside the home are served"
}

fm_test_run \
  test_outbox_reaches_the_app_once \
  test_work_goes_through_the_inbox \
  test_spoken_decisions_need_a_later_yes \
  test_brief_speech_keeps_the_question \
  test_gateway_mock_round_trip \
  test_echo_filter_and_voice_gate \
  test_local_turns_are_transcribed \
  test_activity_views_read_firstmate \
  test_specs_are_grouped_by_skill
