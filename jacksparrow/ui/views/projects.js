/* Projects: one card per project with what is open, what landed, and how it ships. */
{
const {el, ago} = window.JSViews;
const style = document.createElement('style');
style.textContent = `
.pgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}
.pcard{background:var(--hull);border-radius:12px;padding:14px;border-top:4px solid var(--brass)}
.pcard h4{margin:0 0 10px;font:400 24px/1 "Pirata One",Georgia,serif;color:var(--parch)}
.pcard dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin:0 0 10px}
.pcard dt{font-size:12px;color:var(--mute)}.pcard dd{margin:0;font-size:24px;font-weight:600}
.pcard dd.hot{color:var(--red)}.pcard dd.warm{color:var(--brass-hi)}
.pcard small{display:block;color:var(--mute);font-size:13px}
.pcard .bar{height:6px;background:var(--line);border-radius:3px;overflow:hidden;display:flex;margin:8px 0}
.pcard .bar i{display:block;height:100%}`;
document.head.append(style);
const DELIVERY = {'no-mistakes':'full review pipeline, then a pull request', 'direct-PR':'straight to a pull request', 'local-only':'merged locally, no pull request'};

function render(root, data){
  if (!data.projects.length) return root.append(el('p', {className:'empty-view', textContent:'No projects yet. Ask the first mate to add one.'}));
  const grid = el('div', {className:'pgrid'});
  for (const p of data.projects) {
    const total = p.in_flight + p.queued + p.review || 1;
    const seg = (n, color) => n ? el('i', {style:'width:' + (100 * n / total) + '%;background:' + color}) : null;
    grid.append(el('div', {className:'pcard'}, el('h4', {textContent:p.name}),
      el('dl', {},
        el('div', {}, el('dt', {textContent:'At work'}), el('dd', {textContent:String(p.in_flight)})),
        el('div', {}, el('dt', {textContent:'Queued'}), el('dd', {textContent:String(p.queued)})),
        el('div', {}, el('dt', {textContent:'Ready for review'}), el('dd', {className:p.review ? 'warm' : '', textContent:String(p.review)})),
        el('div', {}, el('dt', {textContent:'Needs you'}), el('dd', {className:p.decisions ? 'hot' : '', textContent:String(p.decisions)}))),
      el('div', {className:'bar', title:'At work, ready for review, queued'}, seg(p.in_flight, 'var(--ok)'), seg(p.review, 'var(--brass)'), seg(p.queued, 'var(--mute)')),
      el('small', {textContent:p.last_landed ? 'Last landed ' + ago(p.last_landed) : 'Nothing landed yet'}),
      p.delivery ? el('small', {textContent:'Ships by ' + (DELIVERY[p.delivery] || p.delivery)}) : null));
  }
  root.append(grid);
}
window.JSViews.register('projects', {title:'Projects', render});
}
