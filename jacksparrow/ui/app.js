/* Jacksparrow app: talks to the gateway over /ws, or runs a scripted demo when
   no gateway answers (for example when the page is opened as a preview). */
{
const $ = id => document.getElementById(id);
const S = {ws:null, demo:false, config:{}, keys:{}, settings:{engine:'deepgram', voice_mode:'brief'},
  inputRate:16000, micOn:false, hearing:false, turnOpen:false, playing:false, msgs:{}, said:false};
const token = new URLSearchParams(location.search).get('token');
const api = (path, body) => fetch(path + (token ? '?token=' + encodeURIComponent(token) : ''),
  body === undefined ? {} : {method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify(body)})
  .then(r => r.json());

/* ---------------- conversation ---------------- */
const who = {you:'You', quartermaster:'Quartermaster', firstmate:'From the first mate'};
function msg(e){
  $('empty').hidden = true;
  const el = document.createElement('div'); el.className = 'm ' + e.from;
  const w = document.createElement('span'); w.className = 'who'; w.textContent = who[e.from] + (e.via === 'voice' ? ' · spoken' : '');
  const body = document.createElement('span'); body.textContent = e.text || '';
  el.append(w, body);
  if (e.url && /^https?:\/\//.test(e.url)) { const a = document.createElement('a'); a.href = e.url; a.textContent = '\nOpen link'; el.append(a); }
  $('thread').append(el); S.msgs[e.id] = {el, body}; scroll();
}
function delta(e){ const m = S.msgs[e.id]; if (m) { m.body.textContent += e.text; scroll(); } }
function end(e){
  const m = S.msgs[e.id]; if (!m || !e.spoken || !e.brief) return;
  const s = document.createElement('span'); s.className = 'spoken'; s.textContent = 'Spoken: ' + e.spoken; m.el.append(s); scroll();
}
function notice(text){ const n = document.createElement('div'); n.className = 'notice'; n.textContent = text; $('thread').append(n); scroll(); }
function scroll(){ const m = $('main'); m.scrollTop = m.scrollHeight; }

/* ---------------- tally and decision cards ---------------- */
function status(s){
  const t = $('tally'); t.textContent = '';
  const part = (n, label, hot) => { const b = document.createElement('b'); b.textContent = n || 0; if (hot && n) b.className = 'hot'; t.append(b, ' ' + label); };
  part(s.working, 'at work · '); part(s.waiting_on_you, 'await your word · ', true); part(s.ready_to_review, 'ready to review');
  if (s.first_mate_listening === false && !S.demo) t.append(' · first mate offline');
  const cards = $('cards'); cards.textContent = '';
  for (const d of s.decisions || []) cards.append(card(d));
}
function card(d){
  const c = document.createElement('div'); c.className = 'card';
  const p = document.createElement('p'); p.textContent = d.title || d.id;
  const row = document.createElement('div'); row.className = 'row';
  const btn = (label, cls, fn) => { const b = document.createElement('button'); b.textContent = label; if (cls) b.className = cls; b.onclick = fn; return b; };
  const base = () => { row.textContent = ''; row.append(btn('Approve', 'yes', () => ask('approve')), btn('Reject', '', () => ask('reject')),
    btn('Reply', '', () => { openType(); $('say').value = 'About "' + (d.title || d.id) + '": '; $('say').focus(); })); };
  const ask = answer => { row.textContent = ''; row.append(btn('Send “' + answer + '”', 'yes', () => {
      send({t:'decide', id:d.id, answer}); row.textContent = 'Sent to the first mate.'; }), btn('Cancel', '', base)); };
  base(); c.append(p, row); return c;
}

/* ---------------- helm (voice) state ---------------- */
function paint(){
  const h = $('helm');
  h.className = 'helm' + (!S.micOn ? ' off' : '') + (S.playing ? ' speaking' : (S.hearing || S.turnOpen) ? ' hearing' : '');
  h.setAttribute('aria-pressed', S.micOn); h.setAttribute('aria-label', S.micOn ? 'Turn voice off' : 'Turn voice on');
  if (!S.said) $('caption').textContent = !S.micOn ? 'Mic is off · tap the compass' : S.playing ? 'Speaking…' : (S.hearing || S.turnOpen) ? 'Hearing you…' : 'Listening';
}
function setPlaying(p){ if (p !== S.playing) { S.playing = p; send({t:'playback', playing:p}); paint(); } }

/* ---------------- playback ---------------- */
let out = null, nextAt = 0, sources = [];
function outCtx(){ if (!out) out = new (window.AudioContext || window.webkitAudioContext)(); if (out.state === 'suspended') out.resume(); return out; }
function playSamples(pcm, rate, force){
  if (!force && S.settings.voice_mode === 'text') return;
  if (!pcm.length) return;
  const ctx = outCtx(), ab = ctx.createBuffer(1, pcm.length, rate), ch = ab.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
  const src = ctx.createBufferSource(); src.buffer = ab; src.connect(ctx.destination);
  nextAt = Math.max(nextAt, ctx.currentTime + 0.03); src.start(nextAt); nextAt += ab.duration;
  sources.push(src); setPlaying(true);
  src.onended = () => { sources = sources.filter(s => s !== src); if (!sources.length && !speechSynthesis.speaking) setPlaying(false); };
}
function playFrame(buf){ playSamples(new Int16Array(buf, 4), new DataView(buf).getUint32(0, true)); }
function playB64(b64, rate){ const bin = atob(b64), u8 = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i); playSamples(new Int16Array(u8.buffer), rate, true); }
function say(text){
  if (S.settings.voice_mode === 'text' || !('speechSynthesis' in window)) return;
  const u = new SpeechSynthesisUtterance(text); u.rate = 1.05;
  u.onstart = () => setPlaying(true);
  u.onend = () => { if (!speechSynthesis.pending && !sources.length) setPlaying(false); };
  speechSynthesis.speak(u);
}
function stopAudio(){ for (const s of sources) try { s.stop(); } catch {} sources = []; nextAt = 0; try { speechSynthesis.cancel(); } catch {} setPlaying(false); }

/* ---------------- microphone: one tap on, one tap off; never push-to-talk ---------------- */
let mic = null;
async function micStart(){
  outCtx();
  if (S.config.stt === 'browser' && S.settings.engine === 'deepgram') return recogStart();
  const stream = await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true, noiseSuppression:true, autoGainControl:true, channelCount:1}});
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const node = ctx.createScriptProcessor(2048, 1, 1), srcNode = ctx.createMediaStreamSource(stream);
  const ratio = ctx.sampleRate / S.inputRate, frame = Math.round(S.inputRate * 0.08);
  const hang = S.settings.engine === 'gpt-live' ? 2500 : 1500;
  let acc = [], pre = [], noise = 0.004, lastVoice = 0, streaming = false, idleAt = 0;
  node.onaudioprocess = ev => {
    const x = ev.inputBuffer.getChannelData(0);
    for (let i = 0; i < x.length / ratio; i++) acc.push(x[Math.floor(i * ratio)] || 0);
    while (acc.length >= frame) {
      const f = acc.splice(0, frame); let e = 0; for (const v of f) e += v * v;
      const rms = Math.sqrt(e / f.length), voiced = rms > Math.max(noise * 3, 0.012), now = performance.now();
      if (!voiced) noise = noise * 0.97 + rms * 0.03; else lastVoice = now;
      S.hearing = now - lastVoice < 300;
      const pcm = new Int16Array(f.length); for (let i = 0; i < f.length; i++) pcm[i] = Math.max(-1, Math.min(1, f[i])) * 32767;
      if (voiced || now - lastVoice < hang || S.turnOpen) {
        if (!streaming) { streaming = true; send({t:'mic', open:true}); pre.forEach(sendBin); pre = []; }
        sendBin(pcm.buffer); idleAt = now;
      } else {
        pre.push(pcm.buffer); if (pre.length > 6) pre.shift();
        if (streaming && now - idleAt > 8000) { streaming = false; send({t:'mic', open:false}); }
      }
    }
    paint();
  };
  srcNode.connect(node); node.connect(ctx.destination);
  mic = {stop(){ node.disconnect(); srcNode.disconnect(); stream.getTracks().forEach(t => t.stop()); ctx.close(); if (streaming) send({t:'mic', open:false}); }};
}
function recogStart(){
  const R = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!R) { notice('This browser cannot transcribe speech. Add a Deepgram key in Settings, or type.'); S.micOn = false; return paint(); }
  const r = new R(); r.continuous = true; r.interimResults = true; r.lang = 'en-US';
  r.onresult = ev => {
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const t = ev.results[i][0].transcript.trim(); if (!t) continue;
      if (S.playing) { stopAudio(); send({t:'barge'}); }
      S.hearing = !ev.results[i].isFinal; caption(t);
      if (ev.results[i].isFinal) send({t:'transcript', text:t});
    }
    paint();
  };
  r.onend = () => { if (S.micOn) try { r.start(); } catch {} };
  r.start(); mic = {stop(){ r.onend = null; r.stop(); }};
}
function caption(t){ S.said = !!t; $('caption').textContent = t || ''; clearTimeout(caption.t); caption.t = setTimeout(() => { S.said = false; paint(); }, 4000); }
function micStop(){ if (mic) mic.stop(); mic = null; S.hearing = false; paint(); }
$('helm').onclick = async () => {
  S.micOn = !S.micOn; paint();
  if (S.micOn) { try { await micStart(); } catch (err) { S.micOn = false; paint(); notice('Microphone unavailable: ' + err.message); } }
  else micStop();
};

/* ---------------- dock controls ---------------- */
const modeName = {full:'Speak all', brief:'Brief', text:'Silent'};
function openType(){ $('form').hidden = false; $('kbd').setAttribute('aria-expanded', 'true'); }
$('kbd').onclick = () => { const open = $('form').hidden; $('form').hidden = !open; $('kbd').setAttribute('aria-expanded', open); if (open) $('say').focus(); };
$('mode').onclick = () => { const order = ['brief', 'full', 'text']; setMode(order[(order.indexOf(S.settings.voice_mode) + 1) % 3]); };
function setMode(mode){ S.settings.voice_mode = mode; paintSettings(); send({t:'settings', voice_mode:mode}); if (mode === 'text') stopAudio(); }
$('form').addEventListener('submit', ev => { ev.preventDefault(); const t = $('say').value.trim(); if (!t) return; outCtx(); send({t:'text', text:t}); $('say').value = ''; });
$('say').addEventListener('keydown', ev => { if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); $('form').requestSubmit(); } });
for (const name of ['deepgram', 'gpt-live']) $('eng-' + name).onclick = () => pickEngine(name);

/* ---------------- settings page ---------------- */
const PROVIDERS = [
  {id:'anthropic', name:'Anthropic', what:'Claude Haiku front desk: understands you and runs the tools. Both modes.', url:'https://console.anthropic.com/settings/keys'},
  {id:'deepgram', name:'Deepgram', what:'Flux speech to text and end-of-turn detection. TTS/STT mode.', url:'https://console.deepgram.com/'},
  {id:'elevenlabs', name:'ElevenLabs', what:'Text to speech, the quartermaster’s voice. TTS/STT mode.', url:'https://elevenlabs.io/app/settings/api-keys'},
  {id:'openai', name:'OpenAI', what:'GPT-Live full-duplex voice. Full duplex mode.', url:'https://platform.openai.com/api-keys'},
];
function pickEngine(name){
  const e = (S.config.engines || {})[name];
  if (e && !e.available) { notice('Full duplex needs an OpenAI key. Add it in Settings.'); return showSettings(true); }
  send({t:'settings', engine:name});
}
function paintSettings(){
  for (const name of ['deepgram', 'gpt-live']) {
    $('eng-' + name).setAttribute('aria-pressed', S.settings.engine === name);
    const radio = document.querySelector('input[name=engine][value="' + name + '"]');
    radio.checked = S.settings.engine === name; $('opt-' + name).classList.toggle('on', radio.checked);
  }
  for (const el of document.querySelectorAll('.need')) {
    el.textContent = '';
    for (const p of el.dataset.needs.split(' ')) {
      const ok = S.keys[p] && S.keys[p].set, s = document.createElement('span');
      s.className = ok ? 'y' : 'n'; s.textContent = (ok ? '✓ ' : '✗ ') + PROVIDERS.find(x => x.id === p).name + '  '; el.append(s);
    }
  }
  $('mode').textContent = modeName[S.settings.voice_mode];
  for (const b of document.querySelectorAll('#modes button')) b.setAttribute('aria-pressed', b.dataset.mode === S.settings.voice_mode);
}
function keyRow(p){
  const box = document.createElement('div'); box.className = 'key';
  const head = document.createElement('header'); const name = document.createElement('b'); name.textContent = p.name;
  const st = document.createElement('span'); const k = S.keys[p.id] || {};
  st.className = 'state' + (k.set ? ' set' : ''); st.textContent = k.set ? 'Saved ' + (k.hint || '') : 'Not set';
  head.append(name, st);
  const what = document.createElement('small'); what.textContent = p.what + ' ';
  const link = document.createElement('a'); link.href = p.url; link.textContent = 'Get a key'; what.append(link);
  const row = document.createElement('div'); row.className = 'row';
  const input = document.createElement('input'); input.type = 'password'; input.id = 'key-' + p.id; input.autocomplete = 'off';
  input.placeholder = k.set ? 'Replace key' : 'Paste ' + p.name + ' key'; input.setAttribute('aria-label', p.name + ' API key');
  const save = document.createElement('button'); save.className = 'save'; save.textContent = 'Save';
  const test = document.createElement('button'); test.textContent = 'Test drive';
  const result = document.createElement('div'); result.className = 'result';
  const show = (ok, text) => { result.className = 'result ' + (ok ? 'ok' : 'bad'); result.textContent = text; };
  save.onclick = async () => {
    if (!input.value.trim()) return show(false, 'Paste a key first.');
    const r = await api('/api/keys', {provider:p.id, value:input.value.trim()});
    if (r.error) return show(false, r.error);
    S.keys = r.keys; S.config = r.config; input.value = ''; renderKeys(); paintSettings();
  };
  test.onclick = async () => {
    result.className = 'result'; result.textContent = 'Testing…';
    const r = await api('/api/test/' + p.id, {});
    show(r.ok, (r.ok ? '✓ ' : '✗ ') + r.detail + ' (' + r.ms + ' ms)');
    if (r.audio) playB64(r.audio, r.rate);
  };
  if (S.demo) { save.disabled = test.disabled = input.disabled = true; }
  row.append(input, save, test); box.append(head, what, row, result); return box;
}
function renderKeys(){ const k = $('keys'); k.textContent = ''; PROVIDERS.forEach(p => k.append(keyRow(p))); }
async function loadVoices(){
  if (S.demo || !(S.keys.elevenlabs && S.keys.elevenlabs.set)) return;
  const r = await api('/api/voices'); const sel = $('voice'); sel.textContent = '';
  if (r.error) { $('voice-result').textContent = r.error; return; }
  for (const v of r.voices) { const o = document.createElement('option'); o.value = v.id; o.textContent = v.name + (v.category ? ' · ' + v.category : ''); o.selected = v.id === S.voiceId; sel.append(o); }
}
$('voice-save').onclick = async () => { const r = await api('/api/voice', {voice_id:$('voice').value}); $('voice-result').textContent = r.error || 'Voice saved.'; if (r.config) S.config = r.config; S.voiceId = r.voice_id; };
$('voice-play').onclick = async () => { $('voice-result').textContent = 'Fetching a sample…'; const r = await api('/api/test/elevenlabs', {}); $('voice-result').textContent = r.detail; if (r.audio) playB64(r.audio, r.rate); };
for (const r of document.querySelectorAll('input[name=engine]')) r.onchange = () => pickEngine(r.value);
for (const b of document.querySelectorAll('#modes button')) b.onclick = () => setMode(b.dataset.mode);
async function showSettings(on){
  $('settings').hidden = !on; $('chat').hidden = on;
  if (on && !S.demo) { const r = await api('/api/setup'); S.keys = r.keys; S.config = r.config; S.voiceId = r.voice_id; renderKeys(); paintSettings(); loadVoices(); }
  if (on && S.demo) { renderKeys(); paintSettings(); }
}
$('gear').onclick = () => showSettings($('settings').hidden);
$('back').onclick = () => showSettings(false);

/* ---------------- gateway events ---------------- */
function onEvent(e){
  switch (e.t) {
    case 'hello': S.config = e.config; S.settings = e.settings; paintSettings(); break;
    case 'engine': S.inputRate = e.input_rate; S.settings.engine = e.name; paintSettings();
      if (S.micOn) { micStop(); S.micOn = true; micStart().catch(err => notice('Microphone: ' + err.message)); } break;
    case 'settings': S.settings = {engine:e.engine, voice_mode:e.voice_mode}; paintSettings(); break;
    case 'status': status(e); break;
    case 'msg': msg(e); break;
    case 'delta': delta(e); break;
    case 'end': end(e); break;
    case 'msg_ignored': S.msgs[e.id] && S.msgs[e.id].el.classList.add('ignored'); break;
    case 'say': say(e.text); break;
    case 'stop': stopAudio(); break;
    case 'caption': caption(e.text); break;
    case 'turn': S.turnOpen = e.open; paint(); break;
    case 'notice': notice(e.text); break;
  }
}
function send(m){ if (S.demo) return Demo.on(m); if (S.ws && S.ws.readyState === 1) S.ws.send(JSON.stringify(m)); }
function sendBin(b){ if (!S.demo && S.ws && S.ws.readyState === 1) S.ws.send(b); }
function conn(cls, text){ $('conn').className = 'dot ' + cls; $('conn').title = text; }
function connect(){
  const q = new URLSearchParams(location.search);
  if (q.has('demo') || !/^https?:$/.test(location.protocol)) return startDemo();
  let opened = false, ws;
  try { ws = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws' + (token ? '?token=' + encodeURIComponent(token) : '')); }
  catch { return startDemo(); }
  ws.binaryType = 'arraybuffer'; S.ws = ws;
  ws.onopen = () => { opened = true; conn('live', 'Connected'); send({t:'hello'}); };
  ws.onmessage = ev => typeof ev.data === 'string' ? onEvent(JSON.parse(ev.data)) : playFrame(ev.data);
  ws.onclose = () => { if (!opened) return startDemo(); conn('down', 'Reconnecting'); setTimeout(connect, 2000); };
}

/* ---------------- demo: scripted events when no gateway is reachable ---------------- */
const Demo = {
  n:0, st:{working:2, waiting_on_you:0, ready_to_review:1, decisions:[]},
  emit(e){ setTimeout(() => onEvent(e), 0); },
  reply(text){ const id = 'd' + (++this.n); this.emit({t:'msg', id, from:'quartermaster', text:''});
    text.split(/(?<=[.!?])\s+/).forEach((s, i) => setTimeout(() => { onEvent({t:'delta', id, text:(i ? ' ' : '') + s}); say(s); }, 300 * (i + 1))); },
  on(m){
    if (m.t === 'hello') { this.emit({t:'hello', config:{stt:'browser', tts:'browser', engines:{deepgram:{available:true}, 'gpt-live':{available:false, why:'needs the gateway'}}}, settings:{engine:'deepgram', voice_mode:'brief'}}); this.emit({t:'status', ...this.st}); this.later(); }
    if (m.t === 'text' || m.t === 'transcript') {
      this.emit({t:'msg', id:'u' + (++this.n), from:'you', text:m.text, via:m.t === 'transcript' ? 'voice' : 'text'});
      if (/status|how|going|ready/i.test(m.text)) this.reply('Aye, captain. Two jobs at work, one pull request ready for review, nothing awaiting your word.');
      else this.reply('Passing that to the first mate. It is logged and will be picked up at its next check.');
    }
    if (m.t === 'decide') { this.st = {...this.st, decisions:[], waiting_on_you:0}; this.emit({t:'status', ...this.st}); this.emit({t:'notice', text:'Your answer (' + m.answer + ') is with the first mate. (demo)'}); }
    if (m.t === 'settings' && m.voice_mode) this.emit({t:'settings', engine:'deepgram', voice_mode:m.voice_mode});
  },
  later(){ setTimeout(() => {
    const text = 'The flaky login test in the web app is fixed. The worker found a race in the session cache and patched it. Pull request 42 is green with low risk. Shall I merge it?';
    const brief = 'The login test fix is green with low risk. Shall I merge it?';
    this.st = {working:1, waiting_on_you:1, ready_to_review:1, decisions:[{id:'web-merge-42', title:'Merge pull request 42, the flaky login fix? Low risk, checks green.'}]};
    this.emit({t:'status', ...this.st}); this.emit({t:'msg', id:'f1', from:'firstmate', text});
    if (S.settings.voice_mode !== 'text') say(S.settings.voice_mode === 'full' ? text : brief);
    this.emit({t:'end', id:'f1', spoken:brief, brief:S.settings.voice_mode === 'brief'});
  }, 4000); }
};
function startDemo(){ S.demo = true; S.ws = null; conn('demo', 'Demo');
  notice('Demo: no gateway connected, so replies are scripted. Run python3 -m jacksparrow to talk to your first mate.'); send({t:'hello'}); }

paint(); connect();
}
