#!/usr/bin/env bash
# fm-remote-bridge.test.sh - unit tests for the mobile remote bridge's pure
# helpers (bin/fm-remote-lib.mjs): transcript parsing, injection argv building,
# and the WebSocket framing/handshake the bridge relies on. The network wiring
# in bin/fm-remote-bridge.mjs is a thin layer over these, so exercising them
# here covers the load-bearing logic without opening a socket.
#
# The assertions live in a Node module (Node is the bridge's runtime); this
# shell wrapper runs it and reports one ok/not-ok line, matching the suite's
# convention (tests/lib.sh).
set -eu

# shellcheck source=tests/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

if ! command -v node >/dev/null 2>&1; then
  echo "ok - fm-remote-bridge: skipped (node not installed)"
  exit 0
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/fm-remote-bridge.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
DRIVER="$TMP/driver.mjs"

cat > "$DRIVER" <<'MJS'
import assert from 'node:assert/strict';
const {
  claudeSlug,
  parseTranscriptLine,
  extractCodexEvents,
  sanitizeCommandText,
  buildInjectCommand,
  wsAcceptKey,
  encodeTextFrame,
  encodeFrame,
  decodeFrames,
  timingSafeTokenEqual,
} = await import(`${process.env.ROOT}/bin/fm-remote-lib.mjs`);

// claudeSlug: every "/" and "." becomes "-" (report section 1.1).
assert.equal(
  claudeSlug('/Users/x/.treehouse/agent/1/agent'),
  '-Users-x--treehouse-agent-1-agent',
  'claudeSlug maps / and . to - and collapses /. into --',
);

// Claude transcript parsing: assistant text yields a text event.
{
  const line = JSON.stringify({
    type: 'assistant',
    message: { role: 'assistant', content: [{ type: 'text', text: 'hello captain' }] },
  });
  const ev = parseTranscriptLine(line, 'claude');
  assert.deepEqual(ev, [{ role: 'assistant', kind: 'text', text: 'hello captain' }], 'claude assistant text event');
}

// Claude thinking + tool_use blocks map to their kinds; text is preserved.
{
  const line = JSON.stringify({
    type: 'assistant',
    message: {
      role: 'assistant',
      content: [
        { type: 'thinking', thinking: 'pondering' },
        { type: 'tool_use', name: 'Bash' },
        { type: 'text', text: 'done' },
      ],
    },
  });
  const ev = parseTranscriptLine(line, 'claude');
  assert.deepEqual(ev, [
    { role: 'assistant', kind: 'thinking', text: 'pondering' },
    { role: 'assistant', kind: 'tool', text: 'Bash' },
    { role: 'assistant', kind: 'text', text: 'done' },
  ], 'claude thinking/tool/text events');
}

// Non-assistant/metadata Claude lines yield nothing.
assert.deepEqual(parseTranscriptLine(JSON.stringify({ type: 'ai-title', title: 'x' }), 'claude'), [], 'claude metadata -> no events');
assert.deepEqual(parseTranscriptLine(JSON.stringify({ type: 'user', message: { role: 'user', content: 'hi' } }), 'claude'), [], 'claude user turn -> no events');

// Blank and malformed lines never throw; they yield [].
assert.deepEqual(parseTranscriptLine('', 'claude'), [], 'blank line -> []');
assert.deepEqual(parseTranscriptLine('{not json', 'claude'), [], 'partial/invalid json -> []');

// Codex rollout parsing: response_item assistant output_text yields a text event.
{
  const obj = {
    type: 'response_item',
    payload: { type: 'message', role: 'assistant', content: [{ type: 'output_text', text: 'codex says hi' }] },
  };
  assert.deepEqual(extractCodexEvents(obj), [{ role: 'assistant', kind: 'text', text: 'codex says hi' }], 'codex assistant output_text');
  assert.deepEqual(parseTranscriptLine(JSON.stringify(obj), 'codex'), [{ role: 'assistant', kind: 'text', text: 'codex says hi' }], 'codex via parseTranscriptLine');
}
// Codex user/developer turns yield nothing.
assert.deepEqual(extractCodexEvents({ type: 'response_item', payload: { type: 'message', role: 'user', content: [{ type: 'input_text', text: 'hi' }] } }), [], 'codex user turn -> no events');
assert.deepEqual(extractCodexEvents({ type: 'session_meta', payload: { cwd: '/x' } }), [], 'codex session_meta -> no events');

// sanitizeCommandText: trims one trailing newline, rejects interior control chars and empties.
assert.equal(sanitizeCommandText('run tests\n'), 'run tests', 'trailing newline trimmed');
assert.throws(() => sanitizeCommandText('a\nb'), /single line/, 'interior newline rejected');
assert.throws(() => sanitizeCommandText('a\rb'), /single line/, 'carriage return rejected');
assert.throws(() => sanitizeCommandText(''), /empty/, 'empty rejected');
assert.throws(() => sanitizeCommandText('\n'), /empty/, 'newline-only rejected');

// buildInjectCommand: argv is [target, text]; FM_HOME threaded via env.
{
  const plan = buildInjectCommand({ fmSend: '/x/bin/fm-send.sh', target: 'firstmate:2', text: 'go\n', fmHome: '/home/fm' });
  assert.equal(plan.cmd, '/x/bin/fm-send.sh', 'inject cmd is fm-send path');
  assert.deepEqual(plan.args, ['firstmate:2', 'go'], 'inject args are [target, sanitized text]');
  assert.equal(plan.env.FM_HOME, '/home/fm', 'FM_HOME set in inject env');
}
assert.throws(() => buildInjectCommand({ fmSend: '', target: 't', text: 'x' }), /fmSend/, 'missing fm-send rejected');
assert.throws(() => buildInjectCommand({ fmSend: '/x', target: '', text: 'x' }), /target/, 'missing target rejected');
assert.throws(() => buildInjectCommand({ fmSend: '/x', target: 't', text: 'a\nb' }), /single line/, 'multiline command rejected');

// wsAcceptKey: the RFC 6455 worked example.
assert.equal(wsAcceptKey('dGhlIHNhbXBsZSBub25jZQ=='), 's3pPLMBiTxaQ9kYGzzhZRbK+xOo=', 'RFC 6455 accept key');

// Frame round trip: server text frame decodes back (unmasked path).
{
  const frame = encodeTextFrame('deploy now');
  const { frames, rest } = decodeFrames(frame);
  assert.equal(frames.length, 1, 'one frame decoded');
  assert.equal(frames[0].opcode, 0x1, 'text opcode');
  assert.equal(frames[0].payload.toString('utf8'), 'deploy now', 'text payload preserved');
  assert.equal(rest.length, 0, 'no leftover bytes');
}

// Masked client frame decodes correctly (RFC 6455 requires client masking).
{
  const payload = Buffer.from('phone cmd', 'utf8');
  const mask = Buffer.from([0x37, 0xfa, 0x21, 0x3d]);
  const masked = Buffer.allocUnsafe(payload.length);
  for (let i = 0; i < payload.length; i += 1) masked[i] = payload[i] ^ mask[i & 3];
  const frame = Buffer.concat([Buffer.from([0x81, 0x80 | payload.length]), mask, masked]);
  const { frames } = decodeFrames(frame);
  assert.equal(frames[0].payload.toString('utf8'), 'phone cmd', 'masked client frame unmasked');
}

// Partial frame: a split buffer yields no frame and returns the bytes as rest.
{
  const frame = encodeTextFrame('later');
  const partial = frame.subarray(0, frame.length - 2);
  const { frames, rest } = decodeFrames(partial);
  assert.equal(frames.length, 0, 'incomplete frame not emitted');
  assert.equal(rest.length, partial.length, 'incomplete bytes returned as rest');
}

// Larger payload uses the 16-bit length path and still round-trips.
{
  const big = 'x'.repeat(1000);
  const { frames } = decodeFrames(encodeFrame(0x1, Buffer.from(big)));
  assert.equal(frames[0].payload.toString('utf8'), big, '16-bit length frame round trip');
}

// timingSafeTokenEqual: equal true, unequal/length-mismatch/type false.
assert.equal(timingSafeTokenEqual('abcd-1234', 'abcd-1234'), true, 'equal tokens match');
assert.equal(timingSafeTokenEqual('abcd-1234', 'abcd-9999'), false, 'different tokens differ');
assert.equal(timingSafeTokenEqual('abc', 'abcd'), false, 'length mismatch differs');
assert.equal(timingSafeTokenEqual(null, 'abcd'), false, 'non-string differs');

console.log('ALL OK');
MJS

out=$(ROOT="$ROOT" node "$DRIVER" 2>&1) || fail "node assertions failed:"$'\n'"$out"
assert_contains "$out" "ALL OK" "driver reached the end"
pass "fm-remote-bridge: transcript parsing, injection argv, and WS framing"
