/* Pull requests: every open PR the crew made, with checks, review and size. */
{
const {el} = window.JSViews;
const style = document.createElement('style');
style.textContent = `
.prs{width:100%;border-collapse:collapse;font-size:14px}
.prs th{text-align:left;color:var(--mute);font-weight:400;font-size:13px;padding:6px 8px;border-bottom:1px solid var(--line)}
.prs td{padding:10px 8px;border-bottom:1px solid var(--line);vertical-align:top}
.prs a{color:var(--brass-hi)}
.pill{display:inline-block;font-size:12px;padding:2px 9px;border-radius:99px;background:var(--hull);color:var(--mute);white-space:nowrap}
.pill.passing,.pill.approved{background:#1d4a35;color:var(--ok)}
.pill.failing,.pill.changes{background:#4a1f1d;color:var(--red)}
.pill.pending,.pill.waiting{background:#4a3b16;color:var(--brass-hi)}
.size{font-variant-numeric:tabular-nums}.size .add{color:var(--ok)}.size .del{color:var(--red)}
.tablewrap{overflow-x:auto}`;
document.head.append(style);
const age = h => h == null ? '' : h < 1 ? Math.round(h * 60) + ' min' : h < 48 ? Math.round(h) + ' h' : Math.round(h / 24) + ' d';
const LABEL = {passing:'checks passing', failing:'checks failing', pending:'checks running', unknown:'checks unknown',
  approved:'approved', changes:'changes requested', waiting:'awaiting review'};

function render(root, data){
  if (!data.prs.length) return root.append(el('p', {className:'empty-view', textContent:'No open pull requests.'}));
  const order = {failing:0, pending:1, passing:2, unknown:3};
  const rows = [...data.prs].sort((a, b) => (order[a.checks] ?? 9) - (order[b.checks] ?? 9));
  const table = el('table', {className:'prs stack'});
  table.append(el('thead', {}, el('tr', {}, ...['Pull request', 'Project', 'Checks', 'Review', 'Size', 'Age'].map(h => el('th', {textContent:h})))));
  const body = el('tbody');
  for (const p of rows) {
    const size = p.additions == null ? el('span', {textContent:''})
      : el('span', {className:'size'}, el('span', {className:'add', textContent:'+' + p.additions}), ' ', el('span', {className:'del', textContent:'\u2212' + p.deletions}));
    body.append(el('tr', {},
      el('td', {}, el('a', {href:p.url, target:'_blank', rel:'noopener', textContent:'#' + (p.number ?? '?') + ' ' + p.title})),
      el('td', {textContent:p.project || ''}),
      el('td', {}, el('span', {className:'pill ' + p.checks, textContent:LABEL[p.checks] || p.checks})),
      el('td', {}, el('span', {className:'pill ' + p.review, textContent:LABEL[p.review] || p.review})),
      el('td', {}, size), el('td', {textContent:age(p.age_hours)})));
  }
  table.append(body);
  root.append(el('div', {className:'tablewrap'}, table));
  if (data.source === 'live') root.append(el('p', {className:'note', textContent:'Checks and reviews are not fetched live yet; links open each pull request.'}));
}
window.JSViews.register('prs', {title:'Pull requests', render});
}
