#!/usr/bin/env node
// fm-remote-bridge.mjs - LAN bridge that streams a live Claude Code / Codex session
// transcript to a phone over WebSocket and injects commands back into the session.
//
// This is the server half of the "mobile bridge" feature (design:
// data/mobile-bridge-m7/report.md, Option A; usage: docs/remote-bridge.md). It is
// launched by bin/fm-remote-bridge.sh, which owns TLS cert, pairing token, LAN IP
// discovery, and the connect banner; this process only consumes what that wrapper
// resolves. Pure logic (transcript parsing, inject argv, WS framing) lives in
// bin/fm-remote-lib.mjs and is unit-tested there.
//
// Two seams, both verified in the design report:
//   OUT: watch the append-only JSONL transcript, push assistant text over WSS.
//   IN:  a command message shells out to fm-send.sh (verified type+submit core).
//
// Zero npm dependencies: HTTPS from node:https, WebSocket framing hand-rolled.
// Binds to a single explicit host (a LAN IP or 127.0.0.1), never 0.0.0.0.

import { createServer } from 'node:https';
import { spawn } from 'node:child_process';
import { readFileSync, existsSync, statSync, open, read, close, readdirSync, watch } from 'node:fs';
import { join, extname, normalize, resolve as resolvePath } from 'node:path';
import { homedir } from 'node:os';
import {
  claudeSlug,
  parseTranscriptLine,
  buildInjectCommand,
  wsAcceptKey,
  encodeTextFrame,
  encodeFrame,
  decodeFrames,
  timingSafeTokenEqual,
} from './fm-remote-lib.mjs';

// --- argument parsing -------------------------------------------------------

function parseArgs(argv) {
  const opts = {
    agent: 'claude',
    host: '127.0.0.1',
    port: 8787,
    replay: 40,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    const next = () => argv[(i += 1)];
    switch (a) {
      case '--agent': opts.agent = next(); break;
      case '--host': opts.host = next(); break;
      case '--port': opts.port = Number(next()); break;
      case '--cert': opts.cert = next(); break;
      case '--key': opts.key = next(); break;
      case '--token': opts.token = next(); break;
      case '--target': opts.target = next(); break;
      case '--transcript': opts.transcript = next(); break;
      case '--cwd': opts.cwd = next(); break;
      case '--web-dir': opts.webDir = next(); break;
      case '--fm-send': opts.fmSend = next(); break;
      case '--fm-home': opts.fmHome = next(); break;
      case '--replay': opts.replay = Number(next()); break;
      default:
        die(`unknown argument: ${a}`);
    }
  }
  return opts;
}

function die(msg) {
  process.stderr.write(`fm-remote-bridge: ${msg}\n`);
  process.exit(2);
}

// --- transcript resolution --------------------------------------------------

// resolveTranscript returns the path to the active transcript for the target
// session, or null. An explicit --transcript wins. Otherwise: Claude derives the
// slug dir from the target cwd and takes the newest *.jsonl; Codex scans its
// date-partitioned sessions tree for the newest rollout-*.jsonl.
function resolveTranscript(opts) {
  if (opts.transcript) return existsSync(opts.transcript) ? opts.transcript : null;
  if (opts.agent === 'codex') return newestCodexRollout();
  if (!opts.cwd) return null;
  const dir = join(homedir(), '.claude', 'projects', claudeSlug(opts.cwd));
  return newestJsonl(dir);
}

function newestJsonl(dir) {
  if (!existsSync(dir)) return null;
  let best = null;
  let bestMtime = -1;
  for (const name of readdirSync(dir)) {
    if (!name.endsWith('.jsonl')) continue;
    const full = join(dir, name);
    let mtime;
    try {
      mtime = statSync(full).mtimeMs;
    } catch {
      continue;
    }
    if (mtime > bestMtime) {
      bestMtime = mtime;
      best = full;
    }
  }
  return best;
}

function newestCodexRollout() {
  const root = join(homedir(), '.codex', 'sessions');
  if (!existsSync(root)) return null;
  let best = null;
  let bestMtime = -1;
  const walk = (dir) => {
    let entries;
    try {
      entries = readdirSync(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) {
      const full = join(dir, e.name);
      if (e.isDirectory()) {
        walk(full);
      } else if (e.name.startsWith('rollout-') && e.name.endsWith('.jsonl')) {
        let mtime;
        try {
          mtime = statSync(full).mtimeMs;
        } catch {
          continue;
        }
        if (mtime > bestMtime) {
          bestMtime = mtime;
          best = full;
        }
      }
    }
  };
  walk(root);
  return best;
}

// --- transcript tailing -----------------------------------------------------

// TranscriptTailer follows one transcript file from a byte offset, parses whole
// appended lines, and calls onEvents(events) for each line that yields any. It
// buffers a partial trailing line until its newline arrives, so a read caught
// mid-append never mis-parses. It also periodically re-resolves the active file
// so a session rollover (a new *.jsonl) is picked up.
class TranscriptTailer {
  constructor(opts, onEvents) {
    this.opts = opts;
    this.onEvents = onEvents;
    this.path = null;
    this.offset = 0;
    this.carry = '';
    this.reading = false;
    this.pending = false;
    this.watcher = null;
    this.resolveTimer = null;
  }

  start() {
    this.switchTo(resolveTranscript(this.opts), /* replay */ true);
    // Re-resolve every 3s to catch a session rollover to a newer file.
    this.resolveTimer = setInterval(() => {
      const latest = resolveTranscript(this.opts);
      if (latest && latest !== this.path) this.switchTo(latest, /* replay */ false);
    }, 3000);
    this.resolveTimer.unref?.();
  }

  switchTo(path, replay) {
    if (!path) return;
    if (this.watcher) {
      this.watcher.close();
      this.watcher = null;
    }
    this.path = path;
    this.carry = '';
    // On the very first attach, seek back so recent turns replay to a fresh
    // client; on a rollover, start from the top of the new (small) file.
    let size = 0;
    try {
      size = statSync(path).size;
    } catch {
      size = 0;
    }
    this.offset = replay ? Math.max(0, size - 256 * 1024) : 0;
    this.pump();
    try {
      this.watcher = watch(path, () => this.pump());
    } catch {
      // Fall back to interval-only polling if watch is unavailable.
    }
  }

  pump() {
    if (!this.path) return;
    if (this.reading) {
      this.pending = true;
      return;
    }
    this.reading = true;
    open(this.path, 'r', (err, fd) => {
      if (err) {
        this.reading = false;
        return;
      }
      let size;
      try {
        size = statSync(this.path).size;
      } catch {
        size = this.offset;
      }
      if (size < this.offset) this.offset = 0; // truncated/replaced
      const toRead = size - this.offset;
      if (toRead <= 0) {
        closeFd(fd);
        this.finishPump();
        return;
      }
      const buf = Buffer.allocUnsafe(toRead);
      read(fd, buf, 0, toRead, this.offset, (rerr, bytes) => {
        closeFd(fd);
        if (!rerr && bytes > 0) {
          this.offset += bytes;
          this.consume(buf.subarray(0, bytes).toString('utf8'));
        }
        this.finishPump();
      });
    });
  }

  finishPump() {
    this.reading = false;
    if (this.pending) {
      this.pending = false;
      this.pump();
    }
  }

  consume(chunk) {
    this.carry += chunk;
    let nl = this.carry.indexOf('\n');
    while (nl !== -1) {
      const line = this.carry.slice(0, nl);
      this.carry = this.carry.slice(nl + 1);
      const events = parseTranscriptLine(line, this.opts.agent);
      if (events.length) this.onEvents(events);
      nl = this.carry.indexOf('\n');
    }
  }

  stop() {
    if (this.watcher) this.watcher.close();
    if (this.resolveTimer) clearInterval(this.resolveTimer);
  }
}

function closeFd(fd) {
  close(fd, () => {});
}

// --- static file serving ----------------------------------------------------

const CONTENT_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.webmanifest': 'application/manifest+json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

function serveStatic(webDir, reqPath, res) {
  let rel = reqPath === '/' ? '/index.html' : reqPath;
  rel = rel.split('?')[0];
  // Resolve and confine to webDir to defeat path traversal.
  const full = normalize(join(webDir, rel));
  const rootAbs = resolvePath(webDir);
  if (!resolvePath(full).startsWith(rootAbs)) {
    res.writeHead(403).end('forbidden');
    return;
  }
  if (!existsSync(full) || !statSync(full).isFile()) {
    res.writeHead(404).end('not found');
    return;
  }
  const type = CONTENT_TYPES[extname(full)] || 'application/octet-stream';
  const headers = { 'content-type': type };
  // Service worker and app shell must always revalidate; models/assets can cache.
  if (rel === '/index.html' || rel === '/sw.js') headers['cache-control'] = 'no-cache';
  res.writeHead(200, headers).end(readFileSync(full));
}

// --- WebSocket connection ---------------------------------------------------

function tokenFromUrl(url, expected) {
  const q = url.indexOf('?');
  if (q === -1) return false;
  const params = new URLSearchParams(url.slice(q + 1));
  return timingSafeTokenEqual(params.get('token') || '', expected);
}

class WsConn {
  constructor(socket) {
    this.socket = socket;
    this.buf = Buffer.alloc(0);
    this.alive = true;
  }

  sendJson(obj) {
    if (!this.alive) return;
    try {
      this.socket.write(encodeTextFrame(JSON.stringify(obj)));
    } catch {
      this.alive = false;
    }
  }

  close() {
    if (!this.alive) return;
    this.alive = false;
    try {
      this.socket.write(encodeFrame(0x8, Buffer.alloc(0)));
      this.socket.end();
    } catch {
      // socket already gone
    }
  }
}

// --- main -------------------------------------------------------------------

function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (!opts.cert || !opts.key) die('missing --cert / --key');
  if (!opts.token) die('missing --token');
  if (!opts.webDir) die('missing --web-dir');
  if (!opts.fmSend) die('missing --fm-send');
  if (opts.agent !== 'claude' && opts.agent !== 'codex') die(`unsupported --agent: ${opts.agent}`);

  const transcript = resolveTranscript(opts);
  if (!transcript) {
    die(`could not find a ${opts.agent} transcript` +
      (opts.cwd ? ` for cwd ${opts.cwd}` : '') +
      '; pass --transcript to point at the session JSONL explicitly.');
  }

  const clients = new Set();
  // Rolling window of recent events so a phone that connects mid-session (or
  // reconnects) is replayed the recent backlog, not just turns from now on.
  const recent = [];
  const RECENT_CAP = Math.max(0, opts.replay) || 40;
  const tailer = new TranscriptTailer(opts, (events) => {
    for (const ev of events) {
      recent.push(ev);
      if (recent.length > RECENT_CAP) recent.shift();
    }
    for (const conn of clients) conn.sendJson({ type: 'events', events });
  });
  tailer.start();

  const tls = { cert: readFileSync(opts.cert), key: readFileSync(opts.key) };
  const server = createServer(tls, (req, res) => {
    if (req.url.split('?')[0] === '/health') {
      res.writeHead(200, { 'content-type': 'text/plain' }).end('ok');
      return;
    }
    serveStatic(opts.webDir, req.url, res);
  });

  server.on('upgrade', (req, socket) => {
    const key = req.headers['sec-websocket-key'];
    if (!key || !tokenFromUrl(req.url || '', opts.token)) {
      socket.write('HTTP/1.1 401 Unauthorized\r\n\r\n');
      socket.destroy();
      return;
    }
    socket.write(
      'HTTP/1.1 101 Switching Protocols\r\n' +
      'Upgrade: websocket\r\n' +
      'Connection: Upgrade\r\n' +
      `Sec-WebSocket-Accept: ${wsAcceptKey(key)}\r\n\r\n`,
    );
    const conn = new WsConn(socket);
    clients.add(conn);
    conn.sendJson({ type: 'hello', agent: opts.agent, target: opts.target, transcript: tailer.path });
    if (recent.length) conn.sendJson({ type: 'events', events: recent, replay: true });

    socket.on('data', (chunk) => {
      conn.buf = Buffer.concat([conn.buf, chunk]);
      const { frames, rest } = decodeFrames(conn.buf);
      conn.buf = rest;
      for (const frame of frames) handleFrame(conn, frame, opts);
    });
    const drop = () => {
      conn.alive = false;
      clients.delete(conn);
    };
    socket.on('close', drop);
    socket.on('error', drop);
  });

  server.on('error', (err) => die(`server error: ${err.message}`));
  server.listen(opts.port, opts.host, () => {
    process.stdout.write(`fm-remote-bridge: listening on https://${opts.host}:${opts.port} (agent=${opts.agent})\n`);
    process.stdout.write(`fm-remote-bridge: streaming transcript ${tailer.path}\n`);
  });

  const shutdown = () => {
    tailer.stop();
    for (const conn of clients) conn.close();
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 500).unref?.();
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

function handleFrame(conn, frame, opts) {
  if (frame.opcode === 0x8) {
    conn.close();
    return;
  }
  if (frame.opcode === 0x9) {
    conn.socket.write(encodeFrame(0xa, frame.payload)); // pong
    return;
  }
  if (frame.opcode !== 0x1) return; // only text messages carry commands
  let msg;
  try {
    msg = JSON.parse(frame.payload.toString('utf8'));
  } catch {
    conn.sendJson({ type: 'error', error: 'malformed message' });
    return;
  }
  if (msg.type === 'ping') {
    conn.sendJson({ type: 'pong' });
    return;
  }
  if (msg.type === 'command') {
    injectCommand(conn, msg.text, opts);
    return;
  }
  conn.sendJson({ type: 'error', error: `unknown message type: ${msg.type}` });
}

function injectCommand(conn, text, opts) {
  if (!opts.target) {
    conn.sendJson({ type: 'error', error: 'no injection target configured' });
    return;
  }
  let plan;
  try {
    plan = buildInjectCommand({
      fmSend: opts.fmSend,
      target: opts.target,
      text,
      fmHome: opts.fmHome,
    });
  } catch (e) {
    conn.sendJson({ type: 'error', error: `rejected command: ${e.message}` });
    return;
  }
  const child = spawn(plan.cmd, plan.args, {
    env: { ...process.env, ...plan.env },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stderr = '';
  child.stderr.on('data', (d) => {
    stderr += d.toString();
  });
  child.on('error', (e) => conn.sendJson({ type: 'error', error: `inject failed: ${e.message}` }));
  child.on('close', (code) => {
    if (code === 0) {
      conn.sendJson({ type: 'injected', text: plan.args[1] });
    } else {
      conn.sendJson({ type: 'error', error: `inject not confirmed (exit ${code}): ${stderr.trim().slice(0, 200)}` });
    }
  });
}

main();
