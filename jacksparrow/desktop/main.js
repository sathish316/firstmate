// Jacksparrow desktop shell.
//
// Shows an original splash, starts the Python gateway (python3 -m jacksparrow)
// from this repository unless one is already answering on the port, then opens
// the app in one of two window modes, switchable from the app's Settings:
//
//   desktop  a full-size window filling the screen's work area (resizable)
//   mobile   440 x 760, resizable, min width 360, inset title bar: the same
//            starting window as the captain's Instinctual app
//
// The microphone is allowed only for the gateway's own page. Links open in the
// default browser. A gateway this shell started is stopped when it quits.
//
// Environment: JACKSPARROW_PORT (default 8787), JACKSPARROW_PYTHON (default
// python3, or python on Windows), FM_HOME (passed through to the gateway).
// `--snapshot <dir>` saves the splash and the first app frame as PNGs, then quits.

const { app, BrowserWindow, ipcMain, screen, session, shell, systemPreferences } = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const REPO = path.resolve(__dirname, '..', '..');
const PORT = Number(process.env.JACKSPARROW_PORT || 8787);
const ORIGIN = `http://127.0.0.1:${PORT}`;
const MODES = {
  desktop: { full: true, minWidth: 800, minHeight: 560 },
  mobile: { width: 440, height: 760, minWidth: 360, minHeight: 520 },
};
function bounds(mode) {
  const m = MODES[mode];
  if (!m.full) return { width: m.width, height: m.height, minWidth: m.minWidth, minHeight: m.minHeight };
  const area = screen.getPrimaryDisplay().workAreaSize;
  return { width: area.width, height: area.height, minWidth: m.minWidth, minHeight: m.minHeight };
}
const snapIndex = process.argv.indexOf('--snapshot');
const SNAPSHOT = snapIndex > 0 ? process.argv[snapIndex + 1] : null;

let gateway = null;
let win = null;
let splash = null;

const prefsPath = () => path.join(app.getPath('userData'), 'window.json');
function readMode() {
  try { const m = JSON.parse(fs.readFileSync(prefsPath(), 'utf8')).mode; return MODES[m] ? m : 'desktop'; }
  catch { return 'desktop'; }
}
function writeMode(mode) {
  fs.mkdirSync(path.dirname(prefsPath()), { recursive: true });
  fs.writeFileSync(prefsPath(), JSON.stringify({ mode }));
}

function ping() {
  return new Promise((resolve) => {
    const req = http.get(ORIGIN + '/', { timeout: 800 }, (res) => { res.resume(); resolve(res.statusCode < 500); });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}

function status(text) {
  if (splash && !splash.isDestroyed()) splash.webContents.executeJavaScript(`setStatus(${JSON.stringify(text)})`).catch(() => {});
}

async function ensureGateway() {
  if (await ping()) { status('Found the gateway already running.'); return; }
  status('Starting the gateway…');
  const python = process.env.JACKSPARROW_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  const logPath = path.join(app.getPath('userData'), 'gateway.log');
  fs.mkdirSync(path.dirname(logPath), { recursive: true });
  const log = fs.openSync(logPath, 'a');
  gateway = spawn(python, ['-m', 'jacksparrow', '--port', String(PORT)], {
    cwd: REPO, env: process.env, stdio: ['ignore', log, log],
  });
  let exited = null;
  gateway.on('exit', (code) => { exited = code; gateway = null; });
  gateway.on('error', (err) => { exited = err.message; });
  for (let i = 0; i < 120; i++) {
    if (await ping()) return;
    if (exited !== null) break;
    await new Promise((r) => setTimeout(r, 250));
  }
  const tail = fs.readFileSync(logPath, 'utf8').split('\n').slice(-8).join('\n');
  throw new Error(`The gateway did not start (${exited ?? 'timed out'}).\n${tail}\nLog: ${logPath}`);
}

function applyMode(mode) {
  if (!win) return;
  const b = bounds(mode);
  if (win.isMaximized()) win.unmaximize();
  win.setMinimumSize(b.minWidth, b.minHeight);
  win.setSize(b.width, b.height, true);
  win.center();
  if (MODES[mode].full) win.maximize();
}

function createSplash() {
  splash = new BrowserWindow({
    width: 560, height: 360, frame: false, resizable: false, show: false,
    backgroundColor: '#07141f', webPreferences: { sandbox: true, contextIsolation: true },
  });
  splash.loadFile(path.join(__dirname, 'splash.html'));
  splash.once('ready-to-show', () => splash.show());
}

function createWindow() {
  const mode = readMode();
  win = new BrowserWindow({
    ...bounds(mode), resizable: true, show: false, title: 'Jacksparrow',
    titleBarStyle: 'hiddenInset', backgroundColor: '#0b1e2d',
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: true },
  });
  if (MODES[mode].full) win.maximize();
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(ORIGIN)) { event.preventDefault(); if (/^https?:\/\//.test(url)) shell.openExternal(url); }
  });
  win.once('ready-to-show', async () => {
    if (SNAPSHOT) {
      await new Promise((r) => setTimeout(r, 1500));
      fs.writeFileSync(path.join(SNAPSHOT, 'app.png'), (await win.webContents.capturePage()).toPNG());
      app.quit();
      return;
    }
    win.show();
    if (splash && !splash.isDestroyed()) splash.close();
  });
  win.on('closed', () => { win = null; });
  return win.loadURL(ORIGIN + '/');
}

function allowMicrophoneForGatewayOnly() {
  const ours = (url) => typeof url === 'string' && url.startsWith(ORIGIN);
  session.defaultSession.setPermissionRequestHandler((wc, permission, callback, details) => {
    callback(permission === 'media' && ours(details.requestingUrl || wc.getURL()));
  });
  session.defaultSession.setPermissionCheckHandler((wc, permission, origin) => permission === 'media' && ours(origin));
}

ipcMain.handle('window-mode:get', () => ({ mode: readMode(), modes: MODES }));
ipcMain.handle('window-mode:set', (_e, mode) => {
  if (!MODES[mode]) return { error: 'unknown window mode' };
  writeMode(mode); applyMode(mode);
  return { mode };
});

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
  app.whenReady().then(async () => {
    allowMicrophoneForGatewayOnly();
    createSplash();
    if (SNAPSHOT) {
      await new Promise((r) => splash.once('ready-to-show', r));
      await new Promise((r) => setTimeout(r, 800));
      fs.mkdirSync(SNAPSHOT, { recursive: true });
      fs.writeFileSync(path.join(SNAPSHOT, 'splash.png'), (await splash.webContents.capturePage()).toPNG());
    }
    if (process.platform === 'darwin' && systemPreferences.getMediaAccessStatus('microphone') !== 'granted') {
      await systemPreferences.askForMediaAccess('microphone');
    }
    const started = Date.now();
    try {
      await ensureGateway();
    } catch (err) {
      status(String(err.message).split('\n')[0] + ' See gateway.log in the app data folder.');
      console.error(err.message);
      if (SNAPSHOT) app.quit();
      return;
    }
    status('Hoisting the colours…');
    await new Promise((r) => setTimeout(r, Math.max(0, 1600 - (Date.now() - started))));
    await createWindow();
  });
  app.on('activate', () => { if (!win && app.isReady()) createWindow(); });
  app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
  app.on('before-quit', () => { if (gateway) gateway.kill('SIGTERM'); });
}
