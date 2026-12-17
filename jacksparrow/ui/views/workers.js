/* Workers: look over a worker's shoulder. A read-only tail of its terminal,
   fetched through firstmate's own fm-peek.sh; nothing here can type into it. */
{
const {el} = window.JSViews;
const A = window.JSApp;
const style = document.createElement('style');
style.textContent = `
.workers{display:grid;grid-template-columns:minmax(200px,280px) minmax(0,1fr);gap:12px}
@media(max-width:700px){.workers{grid-template-columns:minmax(0,1fr)}}
.wlist button{display:block;width:100%;text-align:left;background:var(--hull);border-radius:10px;padding:10px 12px;margin-bottom:8px;min-height:auto}
.wlist button[aria-pressed=true]{box-shadow:inset 0 0 0 2px var(--brass)}
.wlist b{display:block;font-size:14px}.wlist small{display:block;color:var(--mute);font-size:12px}
.wstate{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:var(--mute)}
.wstate.busy{background:var(--ok)}.wstate.waiting{background:var(--red)}
.term{background:#02080e;color:#cfe3d4;border:1px solid var(--line);border-radius:10px;padding:12px;font:13px/1.5 ui-monospace,Menlo,Consolas,monospace;min-height:260px;white-space:pre-wrap;overflow-x:auto}
.term .meta{color:var(--mute);margin-bottom:8px;font-family:inherit}`;
document.head.append(style);
let chosen = null, lines = {}, timer = null;

async function load(id){
  const r = await A.api('/api/activity/peek?id=' + encodeURIComponent(id));
  lines[id] = r.error ? ['(' + r.error + ')'] : r.lines;
  const t = document.getElementById('term'); if (t && chosen === id) paint(t, id);
}
function paint(t, id){
  t.textContent = '';
  t.append(el('div', {className:'meta', textContent:'Read-only view \u00b7 refreshes every few seconds'}),
    (lines[id] || ['Loading\u2026']).join('\n'));
}
function render(root, data){
  if (!data.workers.length) return root.append(el('p', {className:'empty-view', textContent:'No workers are running.'}));
  if (!chosen || !data.workers.some(w => w.id === chosen)) chosen = data.workers[0].id;
  const list = el('div', {className:'wlist'});
  for (const w of data.workers) {
    const b = el('button', {}, el('b', {}, el('span', {className:'wstate ' + w.state}), w.task),
      el('small', {textContent:[w.project, w.agent, w.state].filter(Boolean).join(' \u00b7 ')}));
    b.setAttribute('aria-pressed', w.id === chosen);
    b.onclick = () => { chosen = w.id; window.JSViews.show('workers'); };
    list.append(b);
  }
  const term = el('div', {className:'term', id:'term'}); term.setAttribute('aria-label', 'Worker terminal');
  root.append(el('div', {className:'workers'}, list, term));
  paint(term, chosen); load(chosen);
  clearInterval(timer);
  timer = setInterval(() => { if (!document.getElementById('term')) return clearInterval(timer); load(chosen); }, 3000);
}
window.JSViews.register('workers', {title:'Workers', render});
}
