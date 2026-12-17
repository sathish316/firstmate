/* Crew board: every task as a card, in a column per stage. */
{
const {el, ago} = window.JSViews;
const COLUMNS = [
  ['queued', 'Queued'], ['working', 'At work'], ['checking', 'Checking'],
  ['review', 'Ready for review'], ['blocked', 'Blocked'], ['landed', 'Landed'],
];
const style = document.createElement('style');
style.textContent = `
.board{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(210px,1fr);gap:10px;overflow-x:auto;padding-bottom:8px}
.col{background:var(--deep);border:1px solid var(--line);border-radius:12px;padding:10px;min-height:120px}
.col h4{margin:0 0 8px;font-size:14px;color:var(--mute);display:flex;justify-content:space-between}
.col h4 span{color:var(--ink)}
.col.blocked h4 span{color:var(--red)}.col.review h4 span{color:var(--brass-hi)}
.task{background:var(--hull);border-radius:10px;padding:10px;margin-bottom:8px;cursor:pointer;border-left:3px solid var(--line)}
.task.review{border-left-color:var(--brass)}.task.blocked{border-left-color:var(--red)}.task.landed{opacity:.7}
.task b{display:block;font-size:14px;line-height:1.35}
.task small{display:block;color:var(--mute);font-size:12px;margin-top:3px}
.task .more{margin-top:6px;font-size:13px}.task .more a{color:var(--brass-hi)}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}
.chips button{min-height:32px;border-radius:99px;padding:0 12px;font-size:13px;background:var(--hull);color:var(--mute)}
.chips button[aria-pressed=true]{background:var(--brass);color:var(--deep)}`;
document.head.append(style);
let project = '';
const open = new Set();

function render(root, data){
  const projects = [...new Set(data.tasks.map(t => t.project).filter(Boolean))].sort();
  const chips = el('div', {className:'chips'});
  for (const p of ['', ...projects]) {
    const b = el('button', {textContent:p || 'All projects'}); b.setAttribute('aria-pressed', p === project);
    b.onclick = () => { project = p; window.JSViews.show('crew'); }; chips.append(b);
  }
  root.append(chips);
  const board = el('div', {className:'board'});
  for (const [stage, title] of COLUMNS) {
    const tasks = data.tasks.filter(t => t.stage === stage && (!project || t.project === project));
    const col = el('div', {className:'col ' + stage}, el('h4', {}, title, el('span', {textContent:String(tasks.length)})));
    for (const t of tasks) {
      const card = el('div', {className:'task ' + stage, tabIndex:0},
        el('b', {textContent:t.title}),
        el('small', {textContent:[t.project, t.agent].filter(Boolean).join(' \u00b7 ')}),
        t.status ? el('small', {textContent:t.status}) : null,
        t.updated ? el('small', {textContent:ago(t.updated)}) : null);
      if (open.has(t.id)) card.append(el('div', {className:'more'}, el('small', {textContent:'Task ' + t.id}),
        t.pr ? el('a', {href:t.pr, textContent:'Open pull request', target:'_blank', rel:'noopener'}) : null));
      card.onclick = () => { open.has(t.id) ? open.delete(t.id) : open.add(t.id); window.JSViews.show('crew'); };
      col.append(card);
    }
    board.append(col);
  }
  root.append(board);
}
window.JSViews.register('crew', {title:'Crew board', render});
}
