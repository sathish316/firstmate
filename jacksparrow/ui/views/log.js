/* Ship's log: a timeline of what the crew did, newest first, filterable. */
{
const {el, ago} = window.JSViews;
const KIND = {
  start:['\u2693', 'Started'], progress:['\u2022', 'Progress'], working:['\u2022', 'Progress'],
  checking:['\u29d7', 'Checking'], pr:['\u21e1', 'Pull request'], green:['\u2713', 'Green'],
  merged:['\u2714', 'Landed'], blocked:['\u26a0', 'Blocked'], decision:['?', 'Needs you'], note:['\u2709', 'Note'],
};
const style = document.createElement('style');
style.textContent = `
.logbar{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
.logbar input,.logbar select{min-height:40px;background:var(--deep);border:1px solid var(--line);border-radius:10px;padding:0 12px;font-size:15px;color:var(--ink)}
.logbar input{flex:1;min-width:160px}
.entry{display:grid;grid-template-columns:28px minmax(0,1fr) auto;gap:4px 10px;padding:10px 0;border-bottom:1px solid var(--line)}
.entry .ic{width:28px;height:28px;border-radius:50%;display:grid;place-items:center;background:var(--hull);color:var(--brass-hi);font-size:14px}
.entry.blocked .ic,.entry.decision .ic{color:var(--red)}.entry.merged .ic,.entry.green .ic{color:var(--ok)}
.entry p{margin:0;line-height:1.4}.entry small{color:var(--mute);font-size:12px;grid-column:2}
.entry time{color:var(--mute);font-size:12px;white-space:nowrap}`;
document.head.append(style);
let query = '', project = '';

function render(root, data){
  const projects = [...new Set(data.log.map(e => e.project).filter(Boolean))].sort();
  const q = el('input', {type:'search', placeholder:'Search the log', value:query, id:'log-search'});
  q.setAttribute('aria-label', 'Search the log');
  q.oninput = () => { query = q.value; list(); };
  const sel = el('select', {id:'log-project'}); sel.setAttribute('aria-label', 'Project');
  for (const p of ['', ...projects]) sel.append(el('option', {value:p, textContent:p || 'All projects', selected:p === project}));
  sel.onchange = () => { project = sel.value; list(); };
  const box = el('div');
  root.append(el('div', {className:'logbar'}, q, sel), box);
  function list(){
    box.textContent = '';
    const rows = data.log.filter(e => (!project || e.project === project) && (!query || (e.text + ' ' + e.task).toLowerCase().includes(query.toLowerCase())));
    if (!rows.length) box.append(el('p', {className:'empty-view', textContent:'Nothing in the log yet.'}));
    for (const e of rows) {
      const [icon, label] = KIND[e.kind] || ['\u2022', e.kind || 'Event'];
      box.append(el('div', {className:'entry ' + (e.kind || '')},
        el('span', {className:'ic', textContent:icon, title:label}),
        el('p', {textContent:e.text}),
        el('time', {textContent:ago(e.at), dateTime:e.at || ''}),
        el('small', {textContent:[label, e.project, e.task].filter(Boolean).join(' \u00b7 ')})));
    }
  }
  list();
}
window.JSViews.register('log', {title:'Ship\u2019s log', render});
}
