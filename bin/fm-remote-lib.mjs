// fm-remote-lib.mjs - pure helpers for the LAN remote bridge (bin/fm-remote-bridge.mjs).
//
// Everything here is side-effect-free and unit-tested by tests/fm-remote-bridge.test.sh,
// so the network server in fm-remote-bridge.mjs stays a thin wiring layer over
// functions that can be exercised without opening a socket. Two seams the bridge
// depends on are encoded here and nowhere else:
//   - transcript parsing: turning one Claude/Codex JSONL line into renderable events
//     (see docs/remote-bridge.md and data/mobile-bridge-m7/report.md sections 1 and 5);
//   - command injection: building the argv that shells out to bin/fm-send.sh.
// The WebSocket framing helpers implement the parts of RFC 6455 the bridge uses so it
// needs no npm dependency.

import { createHash } from 'node:crypto';

// --- transcript path helpers ------------------------------------------------

// claudeSlug maps a working directory to the Claude transcript sub-directory name
// under ~/.claude/projects/. Claude replaces every "/" and "." in the cwd with "-",
// which is why a path under /.treehouse collapses its leading "/." into "--".
// Verified against ~/.claude/projects on this machine (report section 1.1).
export function claudeSlug(cwd) {
  if (typeof cwd !== 'string' || cwd.length === 0) {
    throw new TypeError('claudeSlug: cwd must be a non-empty string');
  }
  return cwd.replace(/[/.]/g, '-');
}

// --- transcript line parsing ------------------------------------------------

// An "event" is the phone-facing unit the bridge streams: { role, kind, text }.
//   role: "assistant" | "user"
//   kind: "text" | "thinking" | "tool" (assistant) or "text" (user prompt)
// The phone renders assistant text prominently, thinking dimmed, and tool lines compact.

function claudeContentEvents(role, content) {
  const events = [];
  if (typeof content === 'string') {
    if (content.trim() !== '') events.push({ role, kind: 'text', text: content });
    return events;
  }
  if (!Array.isArray(content)) return events;
  for (const block of content) {
    if (!block || typeof block !== 'object') continue;
    if (block.type === 'text' && typeof block.text === 'string') {
      events.push({ role, kind: 'text', text: block.text });
    } else if (block.type === 'thinking' && typeof block.thinking === 'string') {
      events.push({ role, kind: 'thinking', text: block.thinking });
    } else if (block.type === 'tool_use' && typeof block.name === 'string') {
      events.push({ role, kind: 'tool', text: block.name });
    }
    // tool_result blocks (user role) are intentionally not surfaced.
  }
  return events;
}

// extractClaudeEvents turns one parsed Claude transcript object into events.
// Only assistant turns carry renderable content for the phone; metadata sidecar
// records (ai-title, mode, file-history-snapshot, attachment, ...) yield nothing.
export function extractClaudeEvents(obj) {
  if (!obj || typeof obj !== 'object') return [];
  if (obj.type !== 'assistant') return [];
  const message = obj.message;
  if (!message || typeof message !== 'object') return [];
  return claudeContentEvents('assistant', message.content);
}

// extractCodexEvents turns one parsed Codex rollout object into events.
// Codex lines are { timestamp, type, payload }; assistant turns are
// type "response_item" with payload.type "message", payload.role "assistant",
// and content blocks of type "output_text". Verified against a rollout file in
// ~/.codex/sessions on this machine.
export function extractCodexEvents(obj) {
  if (!obj || typeof obj !== 'object') return [];
  if (obj.type !== 'response_item') return [];
  const payload = obj.payload;
  if (!payload || typeof payload !== 'object') return [];
  if (payload.type !== 'message' || payload.role !== 'assistant') return [];
  if (!Array.isArray(payload.content)) return [];
  const events = [];
  for (const block of payload.content) {
    if (!block || typeof block !== 'object') continue;
    // Codex assistant text is "output_text"; tolerate a plain "text" alias too.
    if ((block.type === 'output_text' || block.type === 'text') && typeof block.text === 'string') {
      if (block.text.trim() !== '') events.push({ role: 'assistant', kind: 'text', text: block.text });
    }
  }
  return events;
}

// parseTranscriptLine parses one JSONL line for the given agent and returns its
// events. A blank line or a line that is not valid JSON yields [] rather than
// throwing, so a partial write read mid-append never crashes the tail loop.
export function parseTranscriptLine(line, agent) {
  if (typeof line !== 'string') return [];
  const trimmed = line.trim();
  if (trimmed === '') return [];
  let obj;
  try {
    obj = JSON.parse(trimmed);
  } catch {
    return [];
  }
  return agent === 'codex' ? extractCodexEvents(obj) : extractClaudeEvents(obj);
}

// --- command injection ------------------------------------------------------

// sanitizeCommandText enforces the one-line contract fm-send.sh expects: a single
// line of literal text, no embedded newline/carriage-return/NUL. It trims a single
// trailing newline (browsers often append one) but rejects an interior one, so a
// dictation glitch can never smuggle a second command or a control sequence.
export function sanitizeCommandText(text) {
  if (typeof text !== 'string') throw new TypeError('command text must be a string');
  const stripped = text.replace(/\n$/, '');
  if (stripped === '') throw new Error('command text is empty');
  if (/[\r\n\0]/.test(stripped)) throw new Error('command text must be a single line');
  return stripped;
}

// buildInjectCommand returns { cmd, args, env } to inject one command line into the
// target session by shelling out to fm-send.sh with an explicit backend target
// (fm-send resolves a task id or accepts a "session:window" / "%pane" escape-hatch
// target, and runs the verified type-once-then-retry-Enter submit core). The
// caller spawns cmd with args and the merged env; text is validated first.
export function buildInjectCommand({ fmSend, target, text, fmHome }) {
  if (typeof fmSend !== 'string' || fmSend === '') throw new Error('fmSend path is required');
  if (typeof target !== 'string' || target === '') throw new Error('target is required');
  const clean = sanitizeCommandText(text);
  const env = {};
  if (typeof fmHome === 'string' && fmHome !== '') env.FM_HOME = fmHome;
  return { cmd: fmSend, args: [target, clean], env };
}

// --- WebSocket framing (RFC 6455 subset the bridge uses) --------------------

const WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';

// wsAcceptKey computes the Sec-WebSocket-Accept response value for a client's
// Sec-WebSocket-Key during the opening handshake.
export function wsAcceptKey(secWebSocketKey) {
  if (typeof secWebSocketKey !== 'string' || secWebSocketKey === '') {
    throw new Error('Sec-WebSocket-Key is required');
  }
  return createHash('sha1').update(secWebSocketKey + WS_GUID).digest('base64');
}

// encodeTextFrame builds an unmasked server->client text frame (opcode 0x1).
export function encodeTextFrame(str) {
  return encodeFrame(0x1, Buffer.from(String(str), 'utf8'));
}

// encodeFrame builds an unmasked single frame for the given opcode and payload.
// Server-sent frames are never masked (RFC 6455 section 5.1).
export function encodeFrame(opcode, payloadBuf) {
  const payload = Buffer.isBuffer(payloadBuf) ? payloadBuf : Buffer.from(String(payloadBuf), 'utf8');
  const len = payload.length;
  let header;
  if (len < 126) {
    header = Buffer.alloc(2);
    header[1] = len;
  } else if (len < 65536) {
    header = Buffer.alloc(4);
    header[1] = 126;
    header.writeUInt16BE(len, 2);
  } else {
    header = Buffer.alloc(10);
    header[1] = 127;
    header.writeBigUInt64BE(BigInt(len), 2);
  }
  header[0] = 0x80 | (opcode & 0x0f); // FIN + opcode
  return Buffer.concat([header, payload]);
}

// decodeFrames parses as many complete frames as `buffer` holds and returns
// { frames, rest }. Each frame is { opcode, payload:Buffer }. Incoming client
// frames are masked (RFC 6455 requires it); the mask is applied here. `rest` is
// the leftover bytes of an incomplete trailing frame, to be prepended next read.
export function decodeFrames(buffer) {
  const frames = [];
  let offset = 0;
  while (offset + 2 <= buffer.length) {
    const b0 = buffer[offset];
    const b1 = buffer[offset + 1];
    const opcode = b0 & 0x0f;
    const masked = (b1 & 0x80) !== 0;
    let len = b1 & 0x7f;
    let pos = offset + 2;
    if (len === 126) {
      if (pos + 2 > buffer.length) break;
      len = buffer.readUInt16BE(pos);
      pos += 2;
    } else if (len === 127) {
      if (pos + 8 > buffer.length) break;
      len = Number(buffer.readBigUInt64BE(pos));
      pos += 8;
    }
    let mask;
    if (masked) {
      if (pos + 4 > buffer.length) break;
      mask = buffer.subarray(pos, pos + 4);
      pos += 4;
    }
    if (pos + len > buffer.length) break;
    let payload = buffer.subarray(pos, pos + len);
    if (masked) {
      const unmasked = Buffer.allocUnsafe(len);
      for (let i = 0; i < len; i += 1) unmasked[i] = payload[i] ^ mask[i & 3];
      payload = unmasked;
    }
    frames.push({ opcode, payload });
    offset = pos + len;
  }
  return { frames, rest: buffer.subarray(offset) };
}

// timingSafeTokenEqual compares two tokens without leaking length/position via
// timing. Returns false on any type/shape mismatch.
export function timingSafeTokenEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string') return false;
  const ab = Buffer.from(a, 'utf8');
  const bb = Buffer.from(b, 'utf8');
  if (ab.length !== bb.length) return false;
  let diff = 0;
  for (let i = 0; i < ab.length; i += 1) diff |= ab[i] ^ bb[i];
  return diff === 0;
}
