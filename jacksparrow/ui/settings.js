/* Jacksparrow Settings: one tab per voice mode, spoken replies, echo avoidance.
   Uses window.JSApp from app.js. Values from the gateway are always set as text. */
{
const A = window.JSApp, $ = A.$, S = A.S;
const el = (tag, props = {}, ...kids) => { const n = document.createElement(tag); Object.assign(n, props); n.append(...kids.filter(k => k != null)); return n; };
const btn = (label, fn, cls) => { const b = el('button', {textContent:label, className:cls || ''}); b.onclick = fn; return b; };
const result = () => el('div', {className:'result'});
const show = (box, ok, text) => { box.className = 'result ' + (ok ? 'ok' : 'bad'); box.textContent = text; };
let tab = 'deepgram', keys = {}, voiceId = '', local = null, poll = null;

const PROVIDERS = {
  anthropic:{name:'Anthropic', what:'Claude Haiku front desk: understands you and runs the tools. All modes.', url:'https://console.anthropic.com/settings/keys'},
  deepgram:{name:'Deepgram', what:'Flux speech to text and end-of-turn detection.', url:'https://console.deepgram.com/'},
  elevenlabs:{name:'ElevenLabs', what:'Text to speech: the quartermaster\u2019s voice.', url:'https://elevenlabs.io/app/settings/api-keys'},
  openai:{name:'OpenAI', what:'GPT-Live full-duplex voice.', url:'https://platform.openai.com/api-keys'},
  picovoice:{name:'Picovoice', what:'Eagle voice match, runs on this computer. Only for echo avoidance.', url:'https://console.picovoice.ai/'},
};
const MODES = {
  deepgram:{title:'Cloud STT/TTS', blurb:'Deepgram Flux hears you, Claude Haiku answers, ElevenLabs speaks. Cheapest cloud option; it stops talking when you talk.', keys:['anthropic', 'deepgram', 'elevenlabs']},
  local:{title:'Local STT/TTS', blurb:'Whisper hears you and Kokoro speaks, both on this computer, so your voice never leaves it. Claude Haiku still answers (or scripted replies without a key).', keys:['anthropic']},
  'gpt-live':{title:'Full duplex', blurb:'GPT-Live listens while it talks and handles interruptions itself; Claude Haiku runs the tools. About $3 an hour while connected.', keys:['openai', 'anthropic']},
};

/* ---------- keys ---------- */
function keyRow(id){
  const p = PROVIDERS[id], k = keys[id] || {}, res = result();
  const input = el('input', {type:'password', autocomplete:'off', placeholder:k.set ? 'Replace key' : 'Paste ' + p.name + ' key', id:'key-' + id});
  input.setAttribute('aria-label', p.name + ' API key');
  const save = btn('Save', async () => {
    if (!input.value.trim()) return show(res, false, 'Paste a key first.');
    const r = await A.api('/api/keys', {provider:id, value:input.value.trim()});
    if (r.error) return show(res, false, r.error);
    keys = r.keys; S.config = r.config; render(); A.paintSettings();
  }, 'save');
  const test = btn('Test drive', async () => {
    res.className = 'result'; res.textContent = 'Testing\u2026';
    const r = await A.api('/api/test/' + id, {});
    show(res, r.ok, (r.ok ? '\u2713 ' : '\u2717 ') + r.detail + ' (' + r.ms + ' ms)');
    if (r.audio) A.playB64(r.audio, r.rate);
  });
  if (S.demo) save.disabled = test.disabled = input.disabled = true;
  const state = el('span', {className:'state' + (k.set ? ' set' : ''), textContent:k.set ? 'Saved ' + (k.hint || '') : 'Not set'});
  return el('div', {className:'key'}, el('header', {}, el('b', {textContent:p.name}), state),
    el('small', {}, p.what + ' ', el('a', {href:p.url, textContent:'Get a key'})),
    el('div', {className:'row'}, input, save, test), res);
}

/* ---------- mode tabs ---------- */
function modeHead(name){
  const m = MODES[name], e = (S.config.engines || {})[name] || {}, using = S.settings.engine === name;
  const needs = el('div', {className:'need'});
  for (const id of m.keys) { const ok = keys[id] && keys[id].set; needs.append(el('span', {className:ok ? 'y' : 'n', textContent:(ok ? '\u2713 ' : '\u2717 ') + PROVIDERS[id].name + '  '})); }
  const use = using ? el('span', {className:'state set', textContent:'In use'})
    : btn('Use this mode', () => A.pickEngine(name), 'use');
  if (!using && e.available === false) { use.disabled = true; use.title = e.why || ''; }
  return el('div', {className:'panel'}, el('p', {className:'note', textContent:m.blurb}), needs,
    e.available === false ? el('p', {className:'note', textContent:'Not ready: ' + e.why + '.'}) : null,
    el('div', {className:'row'}, use));
}
function cloudTab(body){
  body.append(modeHead('deepgram'), ...MODES.deepgram.keys.map(keyRow));
  const sel = el('select', {id:'voice'}); sel.setAttribute('aria-label', 'ElevenLabs voice');
  sel.append(el('option', {value:'', textContent:keys.elevenlabs && keys.elevenlabs.set ? 'Loading voices\u2026' : 'Add an ElevenLabs key to list voices'}));
  const res = result();
  body.append(el('div', {className:'key'}, el('b', {textContent:'Quartermaster\u2019s voice'}),
    el('small', {textContent:'Pirate hint: in the ElevenLabs Voice Library, add \u201cPirate Marshal\u201d (a jovial old sea dog with a gristly Cornwall accent) or \u201cDavy\u201d (deep and friendly) to My Voices, then pick it here. Or create your own in Voice Design: \u201ca weathered old quartermaster, deep gravelly voice, warm West Country burr, unhurried and dry-humoured.\u201d'}),
    el('div', {className:'row'}, sel,
      btn('Use voice', async () => { const r = await A.api('/api/voice', {voice_id:sel.value}); show(res, !r.error, r.error || 'Voice saved.'); voiceId = r.voice_id; }, 'save'),
      btn('Play sample', async () => { res.textContent = 'Fetching a sample\u2026'; const r = await A.api('/api/test/elevenlabs', {}); show(res, r.ok, r.detail); if (r.audio) A.playB64(r.audio, r.rate); })),
    res));
  if (!S.demo && keys.elevenlabs && keys.elevenlabs.set) A.api('/api/voices').then(r => {
    sel.textContent = '';
    if (r.error) return show(res, false, r.error);
    for (const v of r.voices) sel.append(el('option', {value:v.id, selected:v.id === voiceId, textContent:v.name + (v.category ? ' \u00b7 ' + v.category : '')}));
  });
}
function duplexTab(body){
  body.append(modeHead('gpt-live'), ...MODES['gpt-live'].keys.map(keyRow),
    el('p', {className:'note', textContent:'GPT-Live speaks in its own voice (marin by default; set config/jacksparrow-live-voice). It pauses after three quiet minutes to save cost.'}));
}

/* ---------- local tab ---------- */
const mb = n => n == null ? '' : n >= 1000 ? (n / 1000).toFixed(1) + ' GB' : n + ' MB';
function setLocal(change){ A.send({t:'settings', local:change}); Object.assign(local.prefs, change); renderLocal(); }
function modelRow(kind, name, info){
  const job = local.jobs[kind + ':' + name], have = local.installed[kind].includes(name), on = local.prefs[kind] === name;
  const row = el('div', {className:'row'});
  if (job && job.state === 'running') row.append(el('span', {className:'state', textContent:'Downloading ' + (job.done_mb || 0) + ' of ' + mb(job.total_mb)}));
  else if (have) row.append(on ? el('span', {className:'state set', textContent:'In use'}) : btn('Use', () => setLocal({[kind]:name}), 'use'),
    btn('Delete', async () => { local = await A.api('/api/local/delete', {kind, name}); renderLocal(); }));
  else row.append(btn('Download ' + mb(info.mb), async () => { local = await A.api('/api/local/download', {kind, name}); renderLocal(); watch(); }, 'use'),
    on ? el('span', {className:'state', textContent:'Selected'}) : btn('Select', () => setLocal({[kind]:name})));
  const pct = job && job.state === 'running' && job.total_mb ? Math.min(100, 100 * job.done_mb / job.total_mb) : null;
  return el('div', {className:'model' + (on ? ' on' : '')}, el('b', {textContent:name}), el('span', {className:'state', textContent:mb(info.mb)}),
    el('small', {textContent:(info.note || '') + (job && job.state === 'failed' ? ' \u2014 download failed: ' + job.error : '')}),
    pct != null ? el('div', {className:'bar'}, el('i', {style:'width:' + pct + '%'})) : null, row);
}
function field(label, input){ return el('label', {className:'field'}, el('span', {textContent:label}), input); }
function renderLocal(){
  const body = $('local-body'); if (!body || !local) return; body.textContent = '';
  const pk = local.packages, ready = pk.whisper.installed && pk.kokoro.installed, inst = local.install || {};
  const fetched = local.catalog.fetched_at ? new Date(local.catalog.fetched_at * 1000).toLocaleDateString() : 'never (built-in list)';
  const res = result();
  body.append(el('div', {className:'panel'},
    el('b', {textContent:'Engines'}),
    el('p', {className:'note', textContent:'faster-whisper ' + (pk.whisper.installed ? (pk.whisper.version || 'installed') : 'not installed') + ' \u00b7 kokoro-onnx ' + (pk.kokoro.installed ? 'installed' : 'not installed')}),
    el('div', {className:'row'}, btn(inst.state === 'running' ? 'Installing\u2026' : ready ? 'Update engines' : 'Install engines', async () => { local = await A.api('/api/local/install', {}); renderLocal(); watch(); }, 'use'),
      btn('Refresh catalog', async () => { res.textContent = 'Checking Hugging Face and GitHub\u2026'; const r = await A.api('/api/local/refresh', {}); if (r.error) return show(res, false, r.error); local = r; renderLocal(); })),
    el('p', {className:'note', textContent:'Catalog last refreshed: ' + fetched + '. ' + ((local.catalog.notes || []).join(' '))}),
    inst.note ? el('p', {className:'note', textContent:inst.note}) : null,
    inst.state === 'failed' || inst.state === 'running' ? el('pre', {className:'log', textContent:inst.log || 'pip is running\u2026'}) : null, res));
  const w = el('div', {className:'panel'}, el('b', {textContent:'Whisper (hearing)'}));
  for (const [name, info] of Object.entries(local.catalog.whisper)) w.append(modelRow('whisper', name, info));
  const k = el('div', {className:'panel'}, el('b', {textContent:'Kokoro (voice)'}));
  for (const [name, info] of Object.entries(local.catalog.kokoro)) k.append(modelRow('kokoro', name, info));
  body.append(w, k);
  const voice = el('select', {}); const voices = local.voices.length ? local.voices : local.voice_hint;
  for (const v of voices) voice.append(el('option', {value:v, selected:v === local.prefs.voice, textContent:v + (local.voice_hint.includes(v) ? '  \u2693 pirate pick' : '')}));
  voice.onchange = () => setLocal({voice:voice.value});
  const speed = el('input', {type:'range', min:0.7, max:1.3, step:0.05, value:local.prefs.speed}); speed.onchange = () => setLocal({speed:+speed.value});
  const lang = el('select', {}); for (const [v, t] of [['en', 'English'], ['auto', 'Detect language']]) lang.append(el('option', {value:v, textContent:t, selected:local.prefs.language === v}));
  lang.onchange = () => setLocal({language:lang.value});
  const silence = el('input', {type:'range', min:400, max:2000, step:100, value:local.prefs.end_silence_ms}); silence.onchange = () => setLocal({end_silence_ms:+silence.value});
  const tres = result();
  body.append(el('div', {className:'panel'}, el('b', {textContent:'Voice and listening'}),
    field('Kokoro voice (British male voices, bm_*, make the best quartermaster)', voice),
    field('Speaking speed: ' + local.prefs.speed + '\u00d7', speed), field('Language', lang),
    field('Your turn ends after ' + local.prefs.end_silence_ms + ' ms of silence', silence),
    el('div', {className:'row'},
      btn('Test voice', async () => { tres.textContent = 'Synthesizing\u2026'; const r = await A.api('/api/local/test-voice', {}); show(tres, r.ok, r.detail + (r.ms ? ' (' + r.ms + ' ms)' : '')); if (r.audio) A.playB64(r.audio, r.rate); }),
      btn('Test hearing (4 s)', async () => { tres.textContent = 'Speak now\u2026'; const pcm = await record(4000); tres.textContent = 'Transcribing\u2026'; const r = await A.api('/api/local/test-hearing', pcm); show(tres, r.ok, r.detail + (r.ms ? ' (' + r.ms + ' ms)' : '')); })),
    tres));
}
function localTab(body){
  body.append(modeHead('local'), el('div', {id:'local-body'}, el('p', {className:'note', textContent:S.demo ? 'Local mode needs the gateway.' : 'Loading the model catalog\u2026'})), keyRow('anthropic'));
  if (S.demo) return;
  A.api('/api/local').then(r => { local = r; renderLocal(); watch(); });
}
function watch(){
  clearInterval(poll);
  const busy = () => local && (Object.values(local.jobs).some(j => j.state === 'running') || (local.install || {}).state === 'running');
  if (!busy()) return;
  poll = setInterval(async () => {
    if ($('settings').hidden) return clearInterval(poll);
    local = await A.api('/api/local'); renderLocal();
    if (!busy()) { clearInterval(poll); refreshSetup(); }
  }, 1500);
}

/* ---------- microphone capture for tests and enrollment (16 kHz PCM) ---------- */
async function record(ms, onChunk){
  const stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true, noiseSuppression:true, channelCount:1}});
  const ctx = new (window.AudioContext || window.webkitAudioContext)(), src = ctx.createMediaStreamSource(stream), node = ctx.createScriptProcessor(4096, 1, 1);
  const ratio = ctx.sampleRate / 16000, all = [];
  node.onaudioprocess = ev => {
    const x = ev.inputBuffer.getChannelData(0), n = Math.floor(x.length / ratio), pcm = new Int16Array(n);
    for (let i = 0; i < n; i++) pcm[i] = Math.max(-1, Math.min(1, x[Math.floor(i * ratio)])) * 32767;
    all.push(pcm); if (onChunk) onChunk(pcm);
  };
  src.connect(node); node.connect(ctx.destination);
  await new Promise(r => setTimeout(r, ms));
  node.disconnect(); src.disconnect(); stream.getTracks().forEach(t => t.stop()); ctx.close();
  const out = new Int16Array(all.reduce((a, b) => a + b.length, 0)); let o = 0; for (const c of all) { out.set(c, o); o += c.length; }
  return out.buffer;
}

/* ---------- echo avoidance ---------- */
function renderEcho(){
  const on = !!S.settings.echo, body = $('echo-body'); $('echo-on').checked = on; body.textContent = '';
  if (!on) return;
  const vm = (S.echo && S.echo.voice_match) || {}, res = result();
  body.append(el('div', {className:'panel'},
    el('p', {className:'note', textContent:'On: the app ignores transcripts that repeat what it just said, and needs louder, longer speech to interrupt itself. \u201cStop\u201d and \u201cwait\u201d always interrupt.'}),
    el('b', {textContent:'Voice match (optional)'}),
    el('p', {className:'note', textContent:'Picovoice Eagle learns your voice on this computer; then only you are heard, never the app, a TV or other people. ' + (vm.available ? '\u2713 Active.' : 'Not active: ' + (vm.why || '') + '.')}),
    el('div', {className:'row'},
      btn(vm.enrolled ? 'Record my voice again' : 'Record my voice (about 20 s)', async () => {
        res.className = 'result'; res.textContent = 'Read anything aloud in your normal voice\u2026';
        let first = true, last = 0, queue = Promise.resolve();
        await record(24000, pcm => { const body = pcm.buffer.slice(0); const q = first ? '/api/echo/enroll?start=1' : '/api/echo/enroll'; first = false;
          queue = queue.then(() => A.api(q, body)).then(r => { if (r.error) show(res, false, r.error); else { last = r.percent; res.textContent = 'Learning your voice: ' + Math.round(last) + '%'; } }); });
        await queue; const r = await A.api('/api/echo/enroll?finish=1', new ArrayBuffer(0));
        if (r.error) return show(res, false, r.error);
        S.echo = r.echo; show(res, r.saved, r.saved ? 'Your voice is saved. Voice match is on.' : 'Not enough speech (' + Math.round(r.percent) + '%). Try again and keep talking.'); renderEcho();
      }, 'use'),
      vm.enrolled ? btn('Forget my voice', async () => { const r = await A.api('/api/echo/forget', {}); S.echo = r.echo; renderEcho(); }) : null),
    res), keyRow('picovoice'));
}
$('echo-on').onchange = () => { S.settings.echo = $('echo-on').checked; A.send({t:'settings', echo:S.settings.echo}); renderEcho(); };

/* ---------- colour themes ---------- */
const THEMES = [
  ['night', 'Night sea', 'Deep navy with brass, the default.', ['#0b1e2d', '#c9a24a', '#f1e4c3']],
  ['parchment', 'Parchment', 'A light chart-table theme for daytime.', ['#f1e6c8', '#8a6420', '#2a1f10']],
  ['kraken', 'Kraken deep', 'Dark sea-green with phosphor teal.', ['#06201f', '#3fb8a1', '#e9f7f3']],
  ['sunset', 'Sunset', 'Dusk purple with warm orange.', ['#2a1530', '#f08a4b', '#ffe9d6']],
];
function renderThemes(){
  const body = $('themes-body'); if (!body) return; body.textContent = '';
  const cur = S.settings.theme || 'night';
  for (const [id, name, blurb, sw] of THEMES) {
    const input = el('input', {type:'radio', name:'theme', value:id, checked:id === cur});
    input.onchange = () => { S.settings.theme = id; A.applyTheme(); A.send({t:'settings', theme:id}); renderThemes(); };
    const swatch = el('span', {style:'display:flex;gap:3px;margin-top:6px'}, ...sw.map(c => el('i', {style:'width:22px;height:14px;border-radius:3px;border:1px solid rgba(127,127,127,.4);background:' + c})));
    body.append(el('label', {className:'opt' + (id === cur ? ' on' : '')}, input, el('span', {}, el('b', {textContent:name}), el('small', {textContent:blurb}), swatch)));
  }
}

/* ---------- views: which tabs to show, and sample data ---------- */
function renderViews(){
  const body = $('views-body'); if (!body) return; body.textContent = '';
  const toggle = (label, blurb, checked, onchange) => {
    const input = el('input', {type:'checkbox', checked}); input.onchange = () => onchange(input.checked);
    return el('label', {className:'opt' + (checked ? ' on' : '')}, input, el('span', {}, el('b', {textContent:label}), blurb ? el('small', {textContent:blurb}) : null));
  };
  body.append(toggle('Use sample data', 'A made-up fleet across four projects, instead of your first mate\u2019s records.', !!S.settings.sample_data,
    on => { S.settings.sample_data = on; A.send({t:'settings', sample_data:on}); renderViews(); }));
  const titles = window.JSViews ? JSViews.titles() : [];
  for (const [name, title] of titles) {
    const on = !(S.settings.views && S.settings.views[name] === false);
    body.append(toggle(title, null, on, v => { S.settings.views = {...(S.settings.views || {}), [name]:v}; A.send({t:'settings', views:{[name]:v}}); renderViews(); window.JSViews && JSViews.sync(); }));
  }
}

/* ---------- desktop window mode (only inside the Electron app) ---------- */
const WINDOW_MODES = [
  ['desktop', 'Desktop', 'A full-size window that fills the screen.'],
  ['mobile', 'Mobile-like', 'A phone-shaped 440 \u00d7 760 window, the same size Instinctual opens at.'],
];
async function renderWindow(){
  const d = window.jacksparrowDesktop; if (!d) return;
  $('window-section').hidden = false;
  const cur = (await d.getWindowMode()).mode, body = $('window-body'); body.textContent = '';
  for (const [id, title, blurb] of WINDOW_MODES) {
    const input = el('input', {type:'radio', name:'window-mode', value:id, checked:id === cur});
    input.onchange = async () => { await d.setWindowMode(id); renderWindow(); };
    body.append(el('label', {className:'opt' + (id === cur ? ' on' : '')}, input, el('span', {}, el('b', {textContent:title}), el('small', {textContent:blurb}))));
  }
}

/* ---------- page ---------- */
function render(){
  for (const b of document.querySelectorAll('.tabs button')) b.setAttribute('aria-selected', b.dataset.tab === tab), b.setAttribute('aria-pressed', b.dataset.tab === tab);
  const body = $('tab-body'); body.textContent = '';
  ({deepgram:cloudTab, local:localTab, 'gpt-live':duplexTab})[tab](body);
  for (const b of document.querySelectorAll('#modes button')) b.setAttribute('aria-pressed', b.dataset.mode === S.settings.voice_mode);
  renderEcho();
  renderThemes();
  renderViews();
  renderWindow();
}
async function refreshSetup(){
  if (S.demo) return render();
  const r = await A.api('/api/setup'); keys = r.keys; S.config = r.config; S.echo = r.echo; voiceId = r.voice_id; render();
}
for (const b of document.querySelectorAll('.tabs button')) b.onclick = () => { tab = b.dataset.tab; render(); };
for (const b of document.querySelectorAll('#modes button')) b.onclick = () => { A.setMode(b.dataset.mode); render(); };
function open(which){ tab = which || S.settings.engine || tab; $('settings').hidden = false; $('chat').hidden = true; refreshSetup(); }
function close(){ $('settings').hidden = true; $('chat').hidden = false; clearInterval(poll); }
$('gear').onclick = () => $('settings').hidden ? open() : close();
$('back').onclick = close;
window.JSSettings = {open, paint(){ if (!$('settings').hidden) { for (const b of document.querySelectorAll('#modes button')) b.setAttribute('aria-pressed', b.dataset.mode === S.settings.voice_mode); renderEcho(); } }};
}
