/* Usage: what the crew's models and the voice providers are costing. */
{
const {el} = window.JSViews;
const style = document.createElement('style');
style.textContent = `
.ugrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:14px}
.upanel{background:var(--hull);border-radius:12px;padding:14px}
.upanel h4{margin:0 0 4px;font-size:15px;color:var(--mute);font-weight:400}
.upanel .total{font-size:34px;font-weight:600;margin-bottom:10px}
.urow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 10px;padding:8px 0;border-top:1px solid var(--line)}
.urow b{font-size:14px}.urow small{color:var(--mute);font-size:12px}.urow .amt{text-align:right;font-variant-numeric:tabular-nums}
.quota{grid-column:1/-1;height:8px;background:var(--deep);border-radius:4px;overflow:hidden}
.quota i{display:block;height:100%;background:var(--brass)}.quota i.hi{background:var(--red)}`;
document.head.append(style);
const money = n => n == null ? '\u2014' : '$' + n.toFixed(2);

function render(root, data){
  const u = data.usage || {crew:[], voice:[]};
  if (!u.crew.length && !u.voice.length) return root.append(el('p', {className:'empty-view', textContent:u.note || 'No usage recorded yet.'}));
  const crewTotal = u.crew.reduce((a, r) => a + (r.spend || 0), 0);
  const voiceTotal = u.voice.reduce((a, r) => a + (r.cost || 0), 0);
  const crew = el('div', {className:'upanel'}, el('h4', {textContent:'Crew models'}), el('div', {className:'total', textContent:money(crewTotal)}));
  for (const r of u.crew) crew.append(el('div', {className:'urow'},
    el('b', {textContent:r.agent + ' \u00b7 ' + r.model}), el('span', {className:'amt', textContent:money(r.spend)}),
    el('div', {className:'quota', title:r.quota_pct + '% of quota used'}, el('i', {className:r.quota_pct >= 80 ? 'hi' : '', style:'width:' + Math.min(100, r.quota_pct || 0) + '%'})),
    el('small', {textContent:(r.quota_pct ?? '?') + '% of quota used'})));
  const voice = el('div', {className:'upanel'}, el('h4', {textContent:'Voice'}), el('div', {className:'total', textContent:money(voiceTotal)}));
  for (const r of u.voice) voice.append(el('div', {className:'urow'},
    el('b', {textContent:r.provider}), el('span', {className:'amt', textContent:money(r.cost)}),
    el('small', {textContent:r.minutes == null ? 'billed by text' : r.minutes + ' min'})));
  root.append(el('div', {className:'ugrid'}, crew, voice));
  if (u.note) root.append(el('p', {className:'note', textContent:u.note}));
}
window.JSViews.register('usage', {title:'Usage', render});
}
