// app.js - firstmate remote PWA client.
//
// Connects to the LAN bridge over WSS, renders streamed assistant turns, and
// sends typed or dictated commands back. Speech-to-text runs on-device in a Web
// Worker (stt-worker.js, transformers.js Whisper) with graceful fallback to the
// browser Web Speech API and finally to text-only. Design:
// data/mobile-bridge-m7/report.md sections 5-6.

const $ = (id) => document.getElementById(id);
const els = {
  status: $('status'),
  pairing: $('pairing'),
  code: $('code'),
  pair: $('pair'),
  pairError: $('pair-error'),
  log: $('log'),
  composer: $('composer'),
  cmd: $('cmd'),
  send: $('send'),
  mic: $('mic'),
  micStatus: $('mic-status'),
};

const TOKEN_KEY = 'fm-remote-token';

// --- token bootstrap --------------------------------------------------------
function initialToken() {
  const fromUrl = new URLSearchParams(location.search).get('token');
  if (fromUrl) {
    localStorage.setItem(TOKEN_KEY, fromUrl);
    // Strip the token from the address bar so it is not left in history.
    history.replaceState(null, '', location.pathname);
    return fromUrl;
  }
  return localStorage.getItem(TOKEN_KEY) || '';
}

let token = initialToken();
let ws = null;
let reconnectTimer = null;

// --- rendering --------------------------------------------------------------
function addTurn(kind, text) {
  const div = document.createElement('div');
  div.className = `turn ${kind}`;
  div.textContent = text;
  els.log.appendChild(div);
  els.log.scrollTop = els.log.scrollHeight;
}

function setStatus(state, label) {
  els.status.className = `status ${state}`;
  els.status.textContent = label;
}

function renderEvent(ev) {
  if (ev.kind === 'text') addTurn('assistant', ev.text);
  else if (ev.kind === 'thinking') addTurn('thinking', ev.text);
  else if (ev.kind === 'tool') addTurn('tool', `used ${ev.text}`);
}

// --- websocket --------------------------------------------------------------
function connect() {
  if (!token) {
    showPairing();
    return;
  }
  els.pairing.hidden = true;
  setStatus('connecting', 'connecting');
  const url = `wss://${location.host}/ws?token=${encodeURIComponent(token)}`;
  ws = new WebSocket(url);

  ws.onopen = () => setStatus('connected', 'connected');
  ws.onmessage = (e) => {
    let msg;
    try {
      msg = JSON.parse(e.data);
    } catch {
      return;
    }
    handleMessage(msg);
  };
  ws.onclose = (e) => {
    setStatus('disconnected', 'offline');
    if (e.code === 1008 || e.code === 1006) {
      // Auth or handshake failure: re-pair rather than hammering reconnects.
    }
    scheduleReconnect();
  };
  ws.onerror = () => {
    // A failed connect with a token usually means a bad/expired code.
    if (els.log.childElementCount === 0) {
      showPairing('Could not connect. Check the secret code and that you accepted the certificate.');
    }
  };
}

function handleMessage(msg) {
  switch (msg.type) {
    case 'hello':
      addTurn('system', `connected to ${msg.agent} session`);
      break;
    case 'events':
      (msg.events || []).forEach(renderEvent);
      break;
    case 'injected':
      addTurn('sent', `➤ ${msg.text}`);
      break;
    case 'error':
      addTurn('error', msg.error || 'error');
      break;
    case 'pong':
      break;
    default:
      break;
  }
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(() => {
    if (token) connect();
  }, 2500);
}

// Keep the socket warm through phone screen-off idling.
setInterval(() => {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'ping' }));
}, 20000);

function sendCommand(text) {
  const trimmed = text.trim();
  if (!trimmed) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    addTurn('error', 'not connected');
    return;
  }
  ws.send(JSON.stringify({ type: 'command', text: trimmed }));
  els.cmd.value = '';
  autoGrow();
}

// --- pairing UI -------------------------------------------------------------
function showPairing(errorText) {
  els.pairing.hidden = false;
  if (errorText) {
    els.pairError.hidden = false;
    els.pairError.textContent = errorText;
  }
}

els.pair.addEventListener('click', () => {
  const code = els.code.value.trim();
  if (!code) return;
  token = code;
  localStorage.setItem(TOKEN_KEY, code);
  els.pairError.hidden = true;
  connect();
});

// --- composer ---------------------------------------------------------------
function autoGrow() {
  els.cmd.style.height = 'auto';
  els.cmd.style.height = `${Math.min(els.cmd.scrollHeight, 120)}px`;
}
els.cmd.addEventListener('input', autoGrow);
els.composer.addEventListener('submit', (e) => {
  e.preventDefault();
  sendCommand(els.cmd.value);
});
els.cmd.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendCommand(els.cmd.value);
  }
});

// --- speech to text ---------------------------------------------------------
import { createDictation } from './stt.js';

const dictation = createDictation({
  onStatus: (text) => {
    els.micStatus.hidden = !text;
    els.micStatus.textContent = text || '';
  },
  onState: (state) => {
    els.mic.classList.toggle('recording', state === 'recording');
    els.mic.classList.toggle('loading', state === 'loading');
  },
  onText: (text) => {
    const sep = els.cmd.value && !els.cmd.value.endsWith(' ') ? ' ' : '';
    els.cmd.value += sep + text;
    autoGrow();
    els.cmd.focus();
  },
  onUnavailable: (reason) => {
    els.mic.disabled = true;
    els.mic.title = reason;
  },
});

els.mic.addEventListener('click', () => dictation.toggle());

// --- service worker (installable PWA) ---------------------------------------
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js').catch(() => {});
}

// --- go ---------------------------------------------------------------------
if (els.code && !token) els.pairing.hidden = false;
connect();
