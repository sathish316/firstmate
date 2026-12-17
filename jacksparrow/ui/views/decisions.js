/* Decisions: everything waiting on the captain, with the context to decide. */
{
const {el} = window.JSViews;
const A = window.JSApp;
const style = document.createElement('style');
style.textContent = `
.decision{background:var(--parch);color:var(--parch-ink);border-radius:8px;padding:14px 16px;margin-bottom:12px;box-shadow:inset 0 0 0 2px #d8c393}
.decision h4{margin:0 0 4px;font-size:17px}
.decision .q{margin:0 0 10px;font-weight:600}
.decision .facts{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}
.decision .facts span{font-size:12px;padding:3px 9px;border-radius:99px;background:#e3cf9f}
.decision .facts .risk-low{background:#cfe6c6}.decision .facts .risk-medium{background:#f3d9a4}.decision .facts .risk-high{background:#f2b8b0}
.decision blockquote{margin:0 0 12px;padding:8px 12px;border-left:3px solid #b89a5a;background:#f7eed6;font-size:14px;line-height:1.5}
.decision .row button{background:#e3cf9f;color:var(--parch-ink)}.decision .row .yes{background:var(--parch-ink);color:var(--parch)}
.decision a{color:#7a4f0c;font-size:14px}.decision .sent{font-weight:600}`;
document.head.append(style);
const sent = {};

function render(root, data){
  if (!data.decisions.length) return root.append(el('p', {className:'empty-view', textContent:'Nothing is waiting on you. The crew has what it needs.'}));
  for (const d of data.decisions) {
    const c = d.context || {};
    const facts = el('div', {className:'facts'},
      d.project ? el('span', {textContent:d.project}) : null,
      c.checks ? el('span', {textContent:'checks ' + c.checks}) : null,
      c.risk ? el('span', {className:'risk-' + c.risk, textContent:c.risk + ' risk'}) : null,
      c.size ? el('span', {textContent:c.size}) : null);
    const row = el('div', {className:'row'});
    const card = el('div', {className:'decision'}, el('h4', {textContent:d.title}), el('p', {className:'q', textContent:d.question}), facts,
      c.excerpt ? el('blockquote', {textContent:c.excerpt}) : null,
      c.pr ? el('p', {}, el('a', {href:c.pr, textContent:'Open the pull request', target:'_blank', rel:'noopener'})) : null, row);
    const btn = (label, cls, fn) => { const b = el('button', {textContent:label, className:cls || ''}); b.onclick = fn; return b; };
    const base = () => { row.textContent = '';
      if (sent[d.id]) return row.append(el('span', {className:'sent', textContent:'Sent \u201c' + sent[d.id] + '\u201d to the first mate.'}));
      row.append(btn('Approve', 'yes', () => ask('approve')), btn('Reject', '', () => ask('reject')), btn('Reply\u2026', '', reply)); };
    const ask = answer => { row.textContent = ''; row.append(
      btn('Send \u201c' + answer + '\u201d', 'yes', () => { A.send({t:'decide', id:d.id, answer}); sent[d.id] = answer; base(); }),
      btn('Cancel', '', base)); };
    const reply = () => { row.textContent = '';
      const input = el('textarea', {rows:2, placeholder:'Your answer for the first mate'}); input.style.width = '100%';
      row.append(input, btn('Send', 'yes', () => { const t = input.value.trim(); if (!t) return input.focus(); A.send({t:'decide', id:d.id, answer:t}); sent[d.id] = t; base(); }), btn('Cancel', '', base));
      input.focus(); };
    base(); root.append(card);
  }
}
window.JSViews.register('decisions', {title:'Decisions', render});
}
