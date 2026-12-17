/* Jacksparrow activity views: a tab bar of views over firstmate's activity.
   Each view lives in ui/views/<name>.js and calls JSViews.register(name, {title, render}).
   The Voice tab is the deck in app.js; views can be switched off in Settings. */
{
const A = window.JSApp, $ = A.$, S = A.S;
const ORDER = ['crew', 'log', 'decisions', 'prs', 'workers', 'projects', 'specs', 'usage'];
const V = {registry:{}, active:'voice', data:null, timer:null, loading:false};

const el = (tag, props = {}, ...kids) => { const n = document.createElement(tag); Object.assign(n, props); n.append(...kids.filter(k => k != null && k !== false)); return n; };
function ago(iso){
  if (!iso) return '';
  const s = (Date.now() - Date.parse(iso)) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return Math.round(s / 60) + ' min ago';
  if (s < 86400) return Math.round(s / 3600) + ' h ago';
  return Math.round(s / 86400) + ' d ago';
}
const enabled = name => !(S.settings.views && S.settings.views[name] === false);

function tabs(){
  const bar = $('viewtabs'); bar.textContent = '';
  if (!enabled(V.active) && V.active !== 'voice') V.active = 'voice';
  const add = (name, title) => {
    const b = el('button', {textContent:title, type:'button'});
    b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', V.active === name);
    b.onclick = () => show(name); bar.append(b);
  };
  add('voice', 'Voice');
  for (const name of ORDER) if (V.registry[name] && enabled(name)) add(name, V.registry[name].title);
}

function show(name){
  if (name !== 'voice' && (!V.registry[name] || !enabled(name))) return;
  if (name !== V.active) V.drawn = null;
  V.active = name; tabs();
  const voice = name === 'voice';
  document.body.classList.toggle('viewing', !voice);
  $('view').hidden = voice;
  clearInterval(V.timer);
  if (!voice) { draw(); refresh(); V.timer = setInterval(() => { if (!document.hidden) refresh(); }, 5000); }
}

async function refresh(){
  if (V.loading) return;
  if (S.demo) { V.data = {error:'The views need the gateway; start python3 -m jacksparrow.'}; return draw(); }
  V.loading = true;
  try { V.data = await A.api('/api/activity'); } catch (err) { V.data = {error:String(err)}; }
  V.loading = false;
  // A view marked quiet (a document reader) is not redrawn by the poll.
  const spec = V.registry[V.active];
  if (!(spec && spec.quiet && V.drawn === V.active)) draw();
}

function draw(){
  const host = $('view'); if (host.hidden) return;
  const keep = host.scrollTop; host.textContent = '';
  const spec = V.registry[V.active]; if (!spec) return;
  const wrap = el('div', {className:'wrap'});
  const head = el('div', {className:'vhead'}, el('h3', {textContent:spec.title}));
  if (V.data && V.data.source === 'sample') head.append(el('span', {className:'badge sample', textContent:'Sample data'}));
  else if (V.data && V.data.source === 'live') head.append(el('span', {className:'badge', textContent:'Live · ' + new Date().toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'})}));
  wrap.append(head);
  if (!V.data) wrap.append(el('p', {className:'empty-view', textContent:'Reading the first mate\u2019s records\u2026'}));
  else if (V.data.error) wrap.append(el('p', {className:'empty-view', textContent:V.data.error}));
  else spec.render(wrap, V.data);
  host.append(wrap); host.scrollTop = keep;
  V.drawn = V.data && !V.data.error ? V.active : null;
}

window.JSViews = {
  register(name, spec){ V.registry[name] = spec; tabs(); },
  sync(){ tabs(); if (V.active !== 'voice') refresh(); },
  show, refresh, el, ago, order:ORDER,
  get data(){ return V.data; },
  titles(){ return ORDER.filter(n => V.registry[n]).map(n => [n, V.registry[n].title]); },
};
tabs();
}
