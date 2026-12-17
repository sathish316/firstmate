/* Specs: documents grouped by the skill that produced them. Markdown specs are
   rendered (and sanitized); HTML artifacts open in a sandboxed frame. */
{
const {el, ago} = window.JSViews;
const A = window.JSApp;
const style = document.createElement('style');
style.textContent = `
.specs{display:grid;grid-template-columns:minmax(240px,320px) minmax(0,1fr);gap:14px;align-items:start}
@media(max-width:760px){.specs{grid-template-columns:minmax(0,1fr)}.specs.reading .dlist{display:none}.specs:not(.reading) .reader{display:none}}
.skillchips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}
.skillchips button{min-height:34px;border-radius:99px;padding:0 12px;font-size:13px;background:var(--hull);color:var(--mute)}
.skillchips button[aria-pressed=true]{background:var(--brass);color:var(--deep);font-weight:600}
.skillchips span{opacity:.75;margin-left:4px}
.dlist button{display:block;width:100%;text-align:left;background:var(--hull);border-radius:10px;padding:10px 12px;margin-bottom:8px;min-height:auto}
.dlist button[aria-pressed=true]{box-shadow:inset 0 0 0 2px var(--brass)}
.dlist b{display:block;font-size:14px;line-height:1.35}.dlist small{display:block;color:var(--mute);font-size:12px;margin-top:3px}
.kind{display:inline-block;font-size:11px;padding:1px 7px;border-radius:99px;margin-right:6px;background:var(--line);color:var(--ink)}
.kind.artifact{background:#4a3b16;color:var(--brass-hi)}.kind.report{background:#1d4a35;color:var(--ok)}
.reader{background:var(--parch);color:var(--parch-ink);border-radius:10px;padding:18px 22px;min-height:300px;overflow-x:auto}
.reader .meta{font-size:13px;color:#6b5838;margin-bottom:10px;display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.reader .meta button{min-height:32px;font-size:13px;background:#e3cf9f;color:var(--parch-ink);padding:0 10px}
.md h1{font-size:24px;margin:0 0 10px}.md h2{font-size:18px;margin:18px 0 6px}.md h3{font-size:16px}
.md p,.md li{line-height:1.6}.md code{background:#efe3c4;padding:1px 4px;border-radius:4px;font-size:.92em}
.md pre{background:#2a1f10;color:#f1e6c8;padding:12px;border-radius:8px;overflow-x:auto}.md pre code{background:none;padding:0}
.md table{border-collapse:collapse;margin:8px 0}.md th,.md td{border:1px solid #c8b07a;padding:6px 10px;text-align:left}
.md a{color:#7a4f0c}
.reader iframe{width:100%;min-height:520px;border:0;border-radius:8px;background:#fff}
.hint{font-size:13px;color:var(--mute);margin-top:14px}.hint code{font-size:12px}`;
document.head.append(style);

let index = null, skill = '', chosen = null, doc = null, loadedAt = 0;
/* A small markdown renderer: escape everything first, then add a safe subset of
   markup (headings, lists, tables, code, emphasis, links), so a document can never
   inject HTML and the reader works offline. */
const esc = t => t.replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
function inline(t){
  return esc(t)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
}
function markdown(src){
  const lines = src.replace(/\r/g, '').split('\n'), out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^```/.test(line)) { const code = []; i++; while (i < lines.length && !/^```/.test(lines[i])) code.push(lines[i++]); i++; out.push('<pre><code>' + esc(code.join('\n')) + '</code></pre>'); continue; }
    const h = line.match(/^(#{1,4})\s+(.*)$/); if (h) { out.push('<h' + h[1].length + '>' + inline(h[2]) + '</h' + h[1].length + '>'); i++; continue; }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      const cells = l => l.trim().replace(/^\||\|$/g, '').split('|').map(c => inline(c.trim()));
      let html = '<table><thead><tr>' + cells(line).map(c => '<th>' + c + '</th>').join('') + '</tr></thead><tbody>'; i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) html += '<tr>' + cells(lines[i++]).map(c => '<td>' + c + '</td>').join('') + '</tr>';
      out.push(html + '</tbody></table>'); continue;
    }
    const list = line.match(/^\s*([-*]|\d+\.)\s+/);
    if (list) {
      const tag = /\d/.test(list[1]) ? 'ol' : 'ul', items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) items.push('<li>' + inline(lines[i++].replace(/^\s*([-*]|\d+\.)\s+/, '')) + '</li>');
      out.push('<' + tag + '>' + items.join('') + '</' + tag + '>'); continue;
    }
    if (!line.trim()) { i++; continue; }
    const para = []; while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|\s*([-*]|\d+\.)\s|\s*\|)/.test(lines[i])) para.push(lines[i++]);
    if (!para.length) para.push(lines[i++]);
    out.push('<p>' + inline(para.join(' ')) + '</p>');
  }
  return out.join('\n');
}
async function loadIndex(force){
  if (!force && index && Date.now() - loadedAt < 10000) return;
  index = await A.api('/api/artifacts'); loadedAt = Date.now();
}
async function open(id){
  chosen = id; doc = null; window.JSViews.show('specs');
  const r = await A.api('/api/artifacts/doc?id=' + encodeURIComponent(id));
  doc = r; window.JSViews.show('specs');
}

function body(reader){
  if (!doc) return reader.append(el('p', {textContent:'Opening\u2026'}));
  if (doc.error) return reader.append(el('p', {textContent:doc.error}));
  const it = doc.item;
  reader.append(el('div', {className:'meta'},
    el('span', {className:'kind ' + it.kind, textContent:it.kind}),
    el('span', {textContent:[it.skill, it.project, ago(it.at)].filter(Boolean).join(' \u00b7 ')}),
    el('span', {textContent:it.path, style:'opacity:.7'}),
    window.matchMedia('(max-width:760px)').matches ? el('button', {textContent:'\u2190 All documents', onclick:() => { chosen = null; window.JSViews.show('specs'); }}) : null));
  if (it.kind === 'artifact') {
    const frame = el('iframe', {title:it.title}); frame.setAttribute('sandbox', 'allow-scripts');
    frame.srcdoc = doc.text; reader.append(frame); return;
  }
  const box = el('div', {className:'md'}); reader.append(box);
  box.innerHTML = markdown(doc.text);   // escaped first; only the safe subset above becomes markup
}

async function render(root){
  await loadIndex(false);
  if (!index || index.error) return root.append(el('p', {className:'empty-view', textContent:(index && index.error) || 'Could not list documents.'}));
  if (skill && !index.skills.some(s => s.skill === skill)) skill = '';
  const chips = el('div', {className:'skillchips'});
  const total = index.items.length;
  for (const s of [{skill:'', count:total}, ...index.skills]) {
    const b = el('button', {}, s.skill || 'All skills', el('span', {textContent:String(s.count)}));
    b.setAttribute('aria-pressed', s.skill === skill);
    b.onclick = () => { skill = s.skill; window.JSViews.show('specs'); };
    chips.append(b);
  }
  root.append(chips);
  const items = index.items.filter(i => !skill || i.skill === skill);
  if (!items.length) {
    root.append(el('p', {className:'empty-view', textContent:'No specs or artifacts yet.'}));
  } else {
    if (!chosen || !items.some(i => i.id === chosen)) { chosen = items[0].id; open(chosen); }
    const list = el('div', {className:'dlist'});
    for (const i of items) {
      const b = el('button', {}, el('b', {textContent:i.title}),
        el('small', {}, el('span', {className:'kind ' + i.kind, textContent:i.kind}), [i.skill, i.project, ago(i.at)].filter(Boolean).join(' \u00b7 ')));
      b.setAttribute('aria-pressed', i.id === chosen);
      b.onclick = () => open(i.id);
      list.append(b);
    }
    const reader = el('article', {className:'reader'});
    root.append(el('div', {className:'specs' + (window.matchMedia('(max-width:760px)').matches && doc ? ' reading' : '')}, list, reader));
    body(reader);
  }
  root.append(el('p', {className:'hint'}, 'Skills list their documents here by running ',
    el('code', {textContent:'bin/fm-artifact-publish.sh --skill <name> <file>'}),
    ', or by mapping a skill to file patterns in ', el('code', {textContent:index.patterns_file}),
    '. Investigation reports appear automatically.'));
}
window.JSViews.register('specs', {title:'Specs', render, quiet:true});
}
