// Evidence (Output A, and Output C for forms): each passage beside the table fields it links to.
import {Fragment, useEffect, useMemo, useRef, useState} from 'react';
import {allLinks, buildModel, getChunks, forget, useLoad, shortSource, RELATION, HOW, dataLabel, counted, t, serverText} from './lib.js';
import Flow from './Flow.jsx';
import {Seg, Empty, Tag, Loading, Problem} from './ui.jsx';
import FormRows from './FormRows.jsx';
import ApproveAll from './ApproveAll.jsx';
import {cellAt, groupPassages} from './group.mjs';

const STATUS = {proposed: 'Not reviewed', corrected: 'Corrected', rejected: 'Removed', degraded: 'Degraded', not_processed: 'Not processed'};
// A person approved a link without changing it (`changed` is empty) or corrected its target or value.
const statusWord = link => link.status === 'corrected' && Array.isArray(link.changed) && !link.changed.length ? 'Approved' : STATUS[link.status] || link.status;
// Why code or the second check doubts a proposed link, and which proposals a rule removed, in plain words.
const flagText = f => f.rule === 'label_match' ? t('Found by the field label, not by the first reading')
  : t('The second check did not confirm this link: {detail}', {detail: serverText(f.detail || '')});
const WITHDRAWN = {'guard:zh_value_not_held': 'the value is not one the field holds', document_context: "another business side than the document's records", verify: 'the second check said no'};
const withdrawnWord = rule => t(WITHDRAWN[rule] || 'a guard rule');
const needsReview = link => link.status !== 'corrected' && link.status !== 'rejected';
// A link "Approve all" approves: not yet reviewed, and naming a field ("No link" proposals are not links).
const approvableLink = link => needsReview(link) && link.definition_id && link.relation !== 'none';
const rawDefinition = link => link.notes?.originalDefinitionId ?? link.definition_id;
// The link a correction names: a stated record (V2_LINK_GROUPS) is named by its group too, so two records of one
// field in one passage are corrected apart.
const target = (ctx, link) => ({dataset: ctx.dataset, kind: 'evidence_link', chunkId: link.chunk_id,
  definitionId: rawDefinition(link) ?? null, ...(link.record_group ? {recordGroup: link.record_group} : {})});
// A true link that is not the record a reader wants keeps its place with a role; Remove means the link is wrong.
const ROLE = {subject: 'subject record', reference: 'reference record', earlier: 'earlier value', hypothetical: 'hypothetical value'};

function entityText(model, entry) {
  const [left, value] = String(entry.key).split('=');
  const [table, column] = left.split('.');
  const field = model.tables.get(table)?.fields.find(item => item.column === column);
  return {name: field ? field.label : left, value};
}

// One link approved as it stands: the correction row Approve all writes for it. A card and a form row both call it.
const approveLink = (ctx, link) => ctx.request('/api/catalog-correction', {method: 'POST', headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({...target(ctx, link), patch: {status: 'corrected'}})});

function LinkEditor({ctx, model, link, onDone}) {
  const [form, setForm] = useState({definitionId: link.definition_id || '', relation: link.relation,
    value: link.stated_value || '', unit: link.unit || '', period: link.period || ''});
  const [state, setState] = useState({});
  const set = key => event => setForm({...form, [key]: event.target.value});
  const choices = [...model.tables.values()].map(table => ({table,
    items: [...table.fields.filter(field => !field.system), ...table.metrics]})).filter(group => group.items.length);
  async function save(event) {
    event.preventDefault();
    const patch = {relation: form.relation, statedValue: form.value.trim() || null, unit: form.unit.trim() || null,
      period: form.period.trim() || null};
    if ((form.definitionId || null) !== (link.definition_id || null)) patch.definitionId = form.definitionId || null;
    setState({busy: true});
    try {
      await ctx.request('/api/catalog-correction', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...target(ctx, link), patch})});
      onDone(true);
    } catch (error) { setState({error: error.message}); }
  }
  return <form className="pf-editor" onSubmit={save}>
    <label>{t('Field')}<select value={form.definitionId} onChange={set('definitionId')}>
      <option value="">{t('No link')}</option>
      {choices.map(group => <optgroup key={group.table.id} label={group.table.label}>
        {group.items.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</optgroup>)}
    </select></label>
    <label>{t('Relation')}<select value={form.relation} onChange={set('relation')}>
      {Object.entries(RELATION).map(([value, text]) => <option key={value} value={value}>{t(text)}</option>)}</select></label>
    <div className="pf-editor-row">
      <label>{t('Stated value')}<input value={form.value} maxLength={200} onChange={set('value')} /></label>
      <label>{t('Unit')}<input value={form.unit} maxLength={200} onChange={set('unit')} /></label>
      <label>{t('Period')}<input value={form.period} maxLength={200} onChange={set('period')} /></label>
    </div>
    {state.error && <p className="pf-error" role="alert">{serverText(state.error)}</p>}
    <div className="pf-actions"><button type="submit" className="button primary" disabled={state.busy}>{state.busy ? t('Saving…') : t('Save correction')}</button>
      <button type="button" className="button secondary" onClick={() => onDone(false)}>{t('Cancel')}</button></div>
  </form>;
}

function LinkCard({ctx, model, link, onSaved}) {
  const [editing, setEditing] = useState(false);
  const [state, setState] = useState({});
  const card = useRef(null);
  const none = link.relation === 'none' || !link.definition_id;
  // One link approved as it stands: the same correction row as Approve all writes for it. Degraded and
  // not-processed links stay with Approve all, which names them in its dialog.
  const canApprove = approvableLink(link) && link.status === 'proposed' && !state.approved;
  async function approve() {
    setState({busy: true});
    try {
      await approveLink(ctx, link);
      setState({approved: true}); onSaved();
      setTimeout(() => card.current?.querySelector('.pf-actions button')?.focus());   // the button is gone: focus its neighbour
    } catch (error) { setState({error: error.message}); }
  }
  async function remove() {
    setState({busy: true});
    try {
      await ctx.request('/api/catalog-correction', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...target(ctx, link), patch: {status: 'rejected'}})});
      onSaved();
    } catch (error) { setState({error: error.message}); }
  }
  async function setRole(event) {
    const role = event.target.value;
    setState({busy: true});
    try {
      await ctx.request('/api/catalog-correction', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...target(ctx, link), patch: {role}})});
      onSaved();
    } catch (error) { setState({error: error.message}); }
  }
  // One explicit decision per key the passage states: no approval of the link, and no approve-all, sets it.
  async function setIdentity(key) {
    setState({busy: true});
    try {
      await ctx.request('/api/catalog-correction', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...target(ctx, link), patch: {identityApproved: key}})});
      setState({}); onSaved();
    } catch (error) { setState({error: error.message}); }
  }
  const approvedKey = link.notes?.identityApproved;
  const identityKeys = none || link.status === 'rejected' ? [] : link.identityKeys || [];
  const role = link.record_role || 'subject';
  const review = link.notes?.roleReview;
  const flags = !none && link.status === 'proposed' && Array.isArray(link.notes?.flag) ? link.notes.flag : [];
  if (editing) return <li className="pf-link editing"><LinkEditor ctx={ctx} model={model} link={link}
    onDone={saved => { setEditing(false); if (saved) onSaved(); }} /></li>;
  return <li className={'pf-link' + (none ? ' none' : '') + (link.status === 'rejected' ? ' removed' : '')} ref={card} data-link>
    <div className="pf-link-head">
      <strong className="pf-target">{none ? t('No link') : model.label(link.definition_id)}</strong>
      {!none && <Tag tone={link.relation === 'states_value_of' ? 'blue' : ''}>{t(RELATION[link.relation] || link.relation)}</Tag>}
      {link.status !== 'proposed' && <Tag tone={link.status === 'corrected' ? 'green' : link.status === 'rejected' ? 'red' : ''}>{t(statusWord(link))}</Tag>}
      {flags.length > 0 && <Tag tone="amber">{t('Needs a closer look')}</Tag>}
      {approvedKey && <Tag tone="green">{t('Identity approved: {key}', {key: approvedKey.split('=').slice(1).join('=')})}</Tag>}
      {!none && role !== 'subject' && <Tag>{t(ROLE[role] || role)}</Tag>}
    </div>
    {!none && review && link.status === 'proposed' && <p className="pf-muted" role="note">{t('Check the role: this value is in the {segment} part of the call, which suggests a {implied}.',
      {segment: t(String(review.segment).replace(/_/g, ' ')), implied: t(ROLE[review.implied] || review.implied)})}</p>}
    {flags.map((f, i) => <p key={i} className="pf-muted pf-flag" role="note">{flagText(f)}</p>)}
    {link.stated_value != null && <p className="pf-value"><span>{t('Stated value')}</span><code>{[link.stated_value, link.unit].filter(Boolean).join(' ')}</code>{link.period && <small>{link.period}</small>}</p>}
    {none && link.notes?.reason && <p className="pf-muted">{serverText(link.notes.reason)}</p>}
    {link.status === 'corrected' && <p className="pf-muted">{t('{status} by {actor}', {status: t(statusWord(link)), actor: link.actor})} · {String(link.recorded_at || '').slice(0, 16).replace('T', ' ')}</p>}
    {state.error && <p className="pf-error" role="alert">{serverText(state.error)}</p>}
    {ctx.readOnly ? null : <div className="pf-actions">
      {canApprove && <button type="button" className="button primary small" disabled={state.busy} onClick={approve} data-approve-one>{state.busy ? t('Approving…') : t('Approve')}</button>}
      <button type="button" className="button secondary small" onClick={() => setEditing(true)}>{t('Edit')}</button>
      {!none && link.status !== 'rejected' && <button type="button" className="button secondary small" disabled={state.busy} onClick={remove}>{t('Remove')}</button>}
      {identityKeys.map(key => key === approvedKey
        ? <button key={key} type="button" className="button secondary small" disabled={state.busy} onClick={() => setIdentity(null)} data-identity-undo>{t('Undo identity approval')}</button>
        : <button key={key} type="button" className="button secondary small" disabled={state.busy} onClick={() => setIdentity(key)} data-identity-approve>{t('Approve identity {key}', {key: key.split('=').slice(1).join('=')})}</button>)}
      {!none && link.status !== 'rejected' && link.relation === 'states_value_of' && <label className="pf-role">{t('Record role')}
        <select value={role} disabled={state.busy} onChange={setRole}>
          {Object.entries(ROLE).map(([value, text]) => <option key={value} value={value}>{t(text)}</option>)}</select></label>}
    </div>}
  </li>;
}

// The entities a passage is about, once per passage. A key stated anywhere in the passage shows as stated.
function Entities({model, links}) {
  const rank = {stated: 0, named: 1, labelled: 1, derived: 2, inherited: 3};
  const keys = new Map();
  links.flatMap(link => link.entity_keys || []).forEach(entry => {
    const known = keys.get(entry.key);
    if (!known || (rank[entry.how] ?? 9) < (rank[known.how] ?? 9)) keys.set(entry.key, entry);
  });
  if (!keys.size) return null;
  return <div className="pf-about"><span className="pf-locator">{t('About')}</span><ul className="pf-entities">{[...keys.values()].map(entry => {
    const {name, value} = entityText(model, entry);
    return <li key={entry.key} title={entry.note || ''}><span>{name}</span> <code>{value}</code> <em>{t(HOW[entry.how] || entry.how)}</em></li>;
  })}</ul></div>;
}

// One passage with its links under or beside it. The uploaded-file page shows the same row, read-only.
export function PassageRow({ctx, model, chunk, links, shown = links, onSaved, onSelect, inText}) {
  const seen = {};
  // onSelect (Evidence only): a click on the passage, or its "Show page" button, moves the original pane to its page.
  // Focus never moves it: tabbing must not change the page or reload the viewer.
  return <li id={'chunk-' + chunk.chunk_id} onClick={onSelect && (() => onSelect(chunk))}
    className={'pf-row' + (ctx.observation === chunk.chunk_id ? ' focus' : '')}>
    <div className="pf-passage"><div className="pf-locator">{t('Passage {number}', {number: Number(chunk.order) + 1})}{chunk.page !== 'None' && !inText ? ' · ' + t('page {number}', {number: Number(chunk.page) + 1}) : ''}
      {onSelect && (inText || chunk.page !== 'None') && <button type="button" className="pf-linkish pf-showpage" onClick={() => onSelect(chunk)}>
        {inText ? t('Show in original') : t('Show page {number}', {number: Number(chunk.page) + 1})}</button>}</div>
      <p>{chunk.text.replace(/^#{1,6}\s+/gm, '')}</p><Entities model={model} links={links} />
      {links.flatMap(link => link.notes?.withdrawn || []).map((w, i) => <p key={i} className="pf-muted pf-withdrawn">
        {t('Removed by a rule: {label} ({reason})', {label: model.label(w.definition_id), reason: withdrawnWord(w.rule)})}</p>)}</div>
    <ul className="pf-links">{shown.map(link => {
      // keyed by the link, not its place: a card's state (an approval in flight) never passes to another link
      const id = [link.chunk_id, rawDefinition(link) || 'none', link.record_group || ''].join('|');
      seen[id] = (seen[id] || 0) + 1;
      return <LinkCard key={id + '|' + seen[id]} ctx={ctx} model={model} link={link} onSaved={onSaved} />;
    })}</ul>
  </li>;
}

const hasLink = links => links.some(link => link.definition_id && link.relation !== 'none' && link.status !== 'rejected');
const NUMBER = /^[-+]?(\d{1,3}(,\d{3})+|\d+)?(\.\d+)?\s*%?$/;
const numeric = values => values.length > 0 && values.every(v => /\d/.test(v) && NUMBER.test(v.trim()));

// A row label (bare) shows the mark only when its passage has a link; it stays selectable either way.
function Cell({item, text, picked, onPick, bare = false, mark = true}) {
  const state = hasLink(item.links) ? 'linked' : 'none';
  return <button type="button" id={'cell-' + item.chunk.chunk_id} className="pf-cell" data-cell data-state={state}
    aria-pressed={picked === item.chunk.chunk_id} onClick={() => onPick(item.chunk.chunk_id)}>
    {mark && !(bare && state === 'none') && <span className={'pf-cell-mark ' + state} role="img" aria-label={t(state === 'linked' ? 'Linked' : 'No link')} />}{text}</button>;
}

// The model fields a form row links to, with the status of each and Approve for an open link (the same call as the card).
function ModelField({ctx, model, item, onSaved}) {
  const [state, setState] = useState({});   // by the link's own identity: chunk, raw definition, record group
  const shown = item.links.filter(link => link.definition_id && link.relation !== 'none' && link.status !== 'rejected');
  if (!shown.length) return <span className="pf-muted">{t('No link')}</span>;
  const idOf = link => [rawDefinition(link), link.record_group || ''].join('|');
  async function approve(link) {
    const id = idOf(link);
    setState(old => ({...old, [id]: {busy: true}}));
    try {
      await approveLink(ctx, link);
      setState(old => ({...old, [id]: {done: true}})); onSaved();
      setTimeout(() => document.getElementById('cell-' + item.chunk.chunk_id)?.focus());   // the button is gone: focus the row
    } catch (error) { setState(old => ({...old, [id]: {error: error.message}})); }
  }
  return <ul className="pf-mf">{shown.map(link => {
    const own = state[idOf(link)] || {};
    const open = approvableLink(link) && link.status === 'proposed' && !own.done;
    const approved = link.status === 'corrected' || own.done;
    return <li key={idOf(link)}><span className="pf-target">{model.label(link.definition_id)}</span>
      {approved && <Tag tone="green">{t('Approved')}</Tag>}
      {link.status !== 'proposed' && !approved && <Tag>{t(statusWord(link))}</Tag>}
      {open && !ctx.readOnly && <button type="button" className="button primary small" disabled={own.busy} onClick={() => approve(link)} data-approve-one>{own.busy ? t('Approving…') : t('Approve')}</button>}
      {own.error && <span className="pf-error" role="alert">{serverText(own.error)}</span>}</li>;
  })}</ul>;
}

// One table or form list. Selecting a cell opens that passage with its link cards directly under the clicked row.
const LONG_FORM = 12;   // a form of more rows than this shows only its linked rows until asked
function PassageGroup({ctx, model, group, keep, onSaved, onPage, filtered}) {
  const where = new Map();   // chunk id -> {item, title}: what the detail header names
  if (group.kind === 'table') {
    group.rows.forEach(row => {
      if (row.head) where.set(row.head.chunk.chunk_id, {item: row.head, title: row.label});
      row.cells.forEach(c => where.set(c.item.chunk.chunk_id, {item: c.item, title: `${row.label} · ${c.label}`}));
    });
  }
  [...(group.footer || []), ...(group.cells || [])].forEach(c => where.set(c.item.chunk.chunk_id, {item: c.item, title: c.label}));
  const [picked, setPicked] = useState(() => where.has(ctx.observation) ? ctx.observation : '');
  const close = () => { const id = picked; setPicked(''); setTimeout(() => document.getElementById('cell-' + id)?.focus()); };
  const pick = id => { if (id === picked) return close(); setPicked(id); onPage?.(where.get(id).item.chunk); };
  const chosen = where.get(picked);
  const shown = chosen && (chosen.item.links.filter(keep).length ? chosen.item.links.filter(keep) : chosen.item.links);
  const ownCells = group.kind === 'table' ? [...group.rows.flatMap(row => row.cells), ...group.footer] : group.cells;
  const linked = ownCells.filter(c => hasLink(c.item.links)).length;
  // Long form: linked rows first. A row stays visible when the filter needs it or it is the chosen (or linked-to) passage.
  const [every, setEvery] = useState(false);
  const folded = group.kind === 'form' && group.cells.length > LONG_FORM && linked > 0 && !every;
  const rowShown = c => !folded || hasLink(c.item.links) || c.item.chunk.chunk_id === picked || (filtered && c.item.links.some(keep));
  // The detail row: a full-width row under the row that holds the chosen passage. Its box stays as wide as the scroll box.
  const detail = span => <tr className="pf-detail-row"><td colSpan={span}><div className="pf-detail-box"><section className="pf-cell-detail" data-cell-detail aria-label={chosen.title}>
    <div className="pf-cell-detail-head"><strong>{chosen.title}</strong>
      <button type="button" className="button secondary small" onClick={close}>{t('Close')}</button></div>
    <ol className="pf-reading"><PassageRow ctx={ctx} model={model} chunk={chosen.item.chunk} links={chosen.item.links} shown={shown} onSaved={onSaved} /></ol>
  </section></div></td></tr>;
  const holds = (...items) => items.some(item => item && item.chunk.chunk_id === picked);
  // A short value (a code, a date, a unit) stays on one line; a long one wraps. A wide table scrolls in its own box.
  const cell = (c, key, className = '', span, mark = true) => <td key={key} colSpan={span}
    className={(className + (c && c.value.length <= 24 ? ' pf-nowrap' : '')).trim() || undefined}>{c && <Cell item={c.item} text={c.value} picked={picked} onPick={pick} mark={mark} />}</td>;
  const nums = new Set(group.kind === 'table' ? group.columns.filter(name =>
    numeric(group.rows.flatMap(row => row.cells.filter(c => c.label === name).map(c => c.value)))) : []);
  return <li className="pf-group pf-card" onKeyDown={event => { if (event.key === 'Escape' && picked) { event.stopPropagation(); close(); } }}>
    <div className="pf-group-head">
      <strong>{group.kind === 'table' ? group.section : ''}</strong>
      <span className="pf-muted">{t('{linked} of {total} linked', {linked, total: ownCells.length})}</span>
      {group.kind === 'table' && <span className="pf-legend" aria-hidden="true"><span><i className="pf-cell-mark linked" />{t('Linked')}</span><span><i className="pf-cell-mark none" />{t('No link')}</span></span>}
    </div>
    <div className="pf-scroll">{group.kind === 'table'
      ? <table data-passage-table aria-label={group.section || t('Table')}>
        <thead><tr><th>{t('Row')}</th>{group.columns.map((name, j) => <th key={j} className={nums.has(name) ? 'num' : ''}>{name}</th>)}</tr></thead>
        <tbody>{group.rows.map((row, r) => <Fragment key={r}><tr>
          <th scope="row">{row.head ? <Cell item={row.head} text={row.label} picked={picked} onPick={pick} bare /> : row.label}</th>
          {group.columns.map((name, j) => cell(cellAt(row, group.columns, j), j, nums.has(name) ? 'num' : ''))}</tr>
          {chosen && holds(row.head, ...row.cells.map(c => c.item)) && detail(group.columns.length + 1)}</Fragment>)}</tbody>
        {group.footer.length > 0 && <tfoot>{group.footer.map((c, n) => <Fragment key={n}><tr><th scope="row">{c.label}</th>
          {cell(c, 'v', '', group.columns.length)}</tr>{chosen && holds(c.item) && detail(group.columns.length + 1)}</Fragment>)}</tfoot>}</table>
      : <table data-passage-form><thead><tr><th>{t('Field')}</th><th>{t('Value')}</th><th>{t('Model field')}</th></tr></thead>
        <tbody>{group.cells.map((c, n) => rowShown(c) && <Fragment key={n}><tr><th scope="row" title={c.title}>{c.label}</th>{cell(c, 'v', '', undefined, false)}
          <td><ModelField ctx={ctx} model={model} item={c.item} onSaved={onSaved} /></td></tr>{chosen && holds(c.item) && detail(3)}</Fragment>)}</tbody></table>}</div>
    {group.kind === 'form' && group.cells.length > LONG_FORM && linked > 0 && <div className="pf-group-more">
      <button type="button" className="button secondary small" data-show-fields aria-expanded={every} onClick={() => setEvery(!every)}>
        {every ? t('Show linked fields only') : t('Show all {count} fields', {count: group.cells.length})}</button></div>}
  </li>;
}

// The original file of the source, from the same route step 1 uses. Any other answer than "available" shows no pane.
function useOriginal(ctx, sourceId) {
  const [found, setFound] = useState({});
  useEffect(() => {
    if (!sourceId || sourceId === 'all') return undefined;
    let live = true;
    ctx.request('/api/original-info?' + new URLSearchParams({dataset: ctx.dataset, sourceId}))
      .then(answer => live && setFound({sourceId, info: answer?.status === 'available' && answer.originalUrl ? answer : null})).catch(() => {});
    return () => { live = false; };
  }, [ctx.dataset, sourceId]);
  return found.sourceId === sourceId ? found.info : null;   // never the previous source's file
}
// An Adobe XFA form shows only its "Please wait..." page in a browser: the pane says so instead of showing a viewer.
const previewKind = (info, xfa) => !info ? '' : xfa ? 'xfa' : !info.canPreview ? '' : /^application\/pdf/.test(info.mimeType) ? 'pdf'
  : /^image\//.test(info.mimeType) ? 'image' : /^audio\//.test(info.mimeType) ? 'audio' : /^text\//.test(info.mimeType) ? 'text' : '';
const TEXT_LIMIT = 200000;
// What to mark in the text of a text source: the chunk's offsets when they cut the chunk's own text out of the file,
// else the chunk's first line where it is found, else nothing.
function markRange(text, chunk) {
  const want = String(chunk?.text || '').trim();
  if (!want) return null;
  const a = Number(chunk.start_offset), b = Number(chunk.end_offset);
  if (Number.isInteger(a) && Number.isInteger(b) && b > a && text.slice(a, b).trim() === want) return [a, b];
  // Offsets do not match (the chunk text drops a heading's "## ", blank lines may differ): find its first line, then its last
  // line after that, and mark the span between when it is about the chunk's size; else the first line only.
  const lines = want.split('\n').map(part => part.replace(/^#{1,6}\s+/, '').trim()).filter(Boolean);
  const first = lines[0], at = first ? text.indexOf(first) : -1;
  if (at < 0) return null;
  const last = lines.at(-1), from = text.indexOf(last, at + first.length);
  const end = lines.length > 1 && from >= 0 ? from + last.length : at + first.length;
  return end - at <= 2 * want.length + 200 ? [at, end] : [at, at + first.length];
}

// The file's text, shown as text only (never HTML) in the app's own font, scrolling inside the pane.
function OriginalText({ctx, sourceId, info, chunk, seq}) {
  const [state, setState] = useState({});
  const box = useRef(null), mark = useRef(null);
  useEffect(() => {
    let live = true;
    setState({});
    // the masked text: the server masks it as it masks the passages (NRIC for everyone, identifiers for a non-admin)
    ctx.request('/api/original-text?' + new URLSearchParams({dataset: ctx.dataset, sourceId}))
      .then(answer => live && setState({text: String(answer.text || ''), truncated: Boolean(answer.truncated)})).catch(() => live && setState({failed: true}));
    return () => { live = false; };
  }, [ctx.dataset, sourceId]);
  const text = (state.text || '').slice(0, TEXT_LIMIT);
  const range = useMemo(() => markRange(text, chunk), [text, chunk]);
  useEffect(() => {
    if (!range || !mark.current || !box.current) return;
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    box.current.scrollTo({top: Math.max(0, mark.current.offsetTop - box.current.clientHeight / 3), behavior: calm ? 'auto' : 'smooth'});
  }, [range, seq]);   // seq: choosing the same passage again scrolls to it again
  if (state.failed) return ctx.readOnly ? <p className="pf-muted">{t('The original text could not be loaded.')}</p>
    : <a className="button secondary small" href={info.originalUrl} target="_blank" rel="noopener noreferrer">{t('Open original')}</a>;
  return <div className="pf-original-text" ref={box} data-original-text tabIndex={0} role="region" aria-label={t('Original of {name}', {name: info.filename})}>
    {state.truncated && <p className="pf-muted" data-original-cut>{t('Showing the first 200,000 characters.')}</p>}
    {range ? <>{text.slice(0, range[0])}<mark ref={mark}>{text.slice(range[0], range[1])}</mark>{text.slice(range[1])}</> : text}
  </div>;
}

function OriginalPane({ctx, sourceId, info, kind, page, chunk, seq, onHide}) {
  const url = info.originalUrl, number = page + 1;
  return <aside className={'pf-original' + (kind === 'xfa' ? ' is-note' : '')} data-original-pane aria-label={t('Original')}>
    <div className="pf-original-head"><div><strong data-original-title>{kind === 'pdf' ? t('Original · page {number}', {number}) : t('Original')}</strong>
      <span className="pf-original-file">{info.filename}</span></div>
      <button type="button" className="button secondary small" onClick={onHide}>{t('Hide original')}</button></div>
    <div className={'pf-original-body' + (kind === 'text' ? ' is-text' : '')}>
      {kind === 'xfa' && <div className="pf-original-note" data-xfa-note><strong>{t('A browser cannot display this Adobe form.')}</strong>
        <p className="pf-muted">{t("The fields beside it are read from the form's own data.")}</p>
        <a className="button secondary small" href={url} target="_blank" rel="noopener noreferrer">{t('Open original')}</a></div>}
      {kind === 'text' && <OriginalText ctx={ctx} sourceId={sourceId} info={info} chunk={chunk} seq={seq} />}
      {/* a changed #page alone does not reload the viewer: the key remounts it */}
      {kind === 'pdf' && <iframe key={number} src={url + '#page=' + number} title={t('Original of {name}', {name: info.filename})} />}
      {kind === 'image' && <img src={url} alt={t('Original image: {name}', {name: info.filename})} />}
      {kind === 'audio' && <audio src={url} controls preload="metadata" aria-label={t('Original of {name}', {name: info.filename})} />}
    </div>
  </aside>;
}

const ALL = 'all';
// 'No link' and 'Other' are group names the code compares in English; every other name is a table label (data).
const tt = name => name === 'No link' || name === 'Other' ? t(name) : name;

function tableOf(model, link) {
  if (link.relation === 'none' || !link.definition_id) return 'No link';
  return model.defs.get(link.definition_id)?.table?.label || 'Other';
}

export default function Evidence({ctx}) {
  const model = useMemo(() => buildModel(ctx.workspace), [ctx.workspace]);
  const links = useLoad(() => allLinks(ctx), [ctx.dataset]);
  const sources = ctx.workspace.sources || [];
  const [view, setView] = useState(ctx.observation ? 'reading' : 'graph');   // graph first; a link to one passage opens the reading view
  const [relation, setRelation] = useState('all');
  const [review, setReview] = useState(false);
  const [table, setTable] = useState('');
  const bySource = useMemo(() => {
    const map = new Map();
    (links.data || []).forEach(link => map.set(link.source_id, [...(map.get(link.source_id) || []), link]));
    return map;
  }, [links.data]);
  const processed = sources.filter(source => bySource.has(source.id));
  const requested = ctx.detail && processed.find(source => shortSource(source.id) === ctx.detail);
  const [sourceId, setSourceId] = useState('');
  // Open on the first document with a linked passage (a readable letter, not a raw form dump), unless a link named one.
  const linked = item => bySource.get(item.id).some(link => link.definition_id);
  const richest = (processed.find(item => linked(item) && item.kind !== 'pdf') || processed.find(linked) || processed[0])?.id;
  // No source chosen: the overall view across every processed source. A passage link opens its own source.
  const current = sourceId || (requested ? requested.id : ctx.observation ? richest : ALL);
  const overall = current === ALL;
  const chunks = useLoad(() => current && !overall ? getChunks(ctx, current) : Promise.resolve([]), [current]);
  const original = useOriginal(ctx, overall ? '' : current);
  // An account that is not an admin gets a pane for a text source only: the server masks text, not a PDF, image or audio.
  const found = previewKind(original, sources.find(item => item.id === current)?.status === 'xfa_render_required');
  const kind = ctx.readOnly && found !== 'text' ? '' : found;
  // What the original pane shows, for one source: the zero-based page and the passage chosen last (a text source marks it)
  const [shownPage, setPage] = useState({source: '', page: 0, chunk: null, seq: 0});
  const page = shownPage.source === current ? shownPage.page : 0, chosenChunk = shownPage.source === current ? shownPage.chunk : null;
  const [pane, setPane] = useState(() => window.matchMedia?.('(min-width: 1100px)').matches ?? false);
  const onPage = chunk => { const n = Number(chunk.page); setPage(old => ({source: current, chunk, seq: old.seq + 1,
    page: chunk.page !== 'None' && Number.isInteger(n) && n >= 0 ? n : old.source === current ? old.page : 0})); };

  if (links.error) return <Problem text={serverText(links.error)} />;
  if (links.loading && !links.data) return <Loading text={t('Reading the evidence links…')} />;
  if (!processed.length) return <Empty title={t('No evidence yet')} text={t('Process a source on the Sources step first. Its passages and links appear here.')} href={ctx.href('ingest')} action={t('Open Sources')} />;

  const mine = overall ? links.data || [] : bySource.get(current) || [];
  const keep = link => (relation === 'all' || link.relation === relation || (relation === 'none' && !link.definition_id))
    && (!review || needsReview(link)) && (!table || tableOf(model, link) === table);
  const summary = new Map();
  mine.forEach(link => summary.set(tableOf(model, link), (summary.get(tableOf(model, link)) || 0) + 1));
  const ordered = [...summary].sort((a, b) => (a[0] === 'No link') - (b[0] === 'No link') || b[1] - a[1]);
  const chunkRows = (chunks.data || []).slice().sort((a, b) => Number(a.order) - Number(b.order));
  const passages = chunkRows.map(chunk => ({chunk, links: mine.filter(link => link.chunk_id === chunk.chunk_id)}))
    .filter(item => item.links.some(keep));
  // Tables and forms are grouped over every passage, so a filter hides a whole table only when none of its cells match.
  const matches = item => item.links.some(keep);
  const groups = groupPassages(chunkRows.map(chunk => ({chunk, links: mine.filter(link => link.chunk_id === chunk.chunk_id)})))
    .filter(group => group.kind === 'prose' ? matches(group.item)
      : (group.cells || [...group.footer, ...group.rows.flatMap(row => [...row.cells, ...(row.head ? [{item: row.head}] : [])])]).some(c => matches(c.item)));
  const source = sources.find(item => item.id === current);
  const saved = () => { forget(ctx.dataset + ':links'); forget(ctx.dataset + ':catalog'); links.reload(); ctx.refreshSteps?.(); };

  const open = id => { setSourceId(id); setTable(''); };
  // Approve all: the links shown (this source, or every readable source; narrowed by the table and relation filters)
  // that are not yet reviewed. "No link" proposals are not links and are left out.
  const approvable = mine.filter(link => approvableLink(link)
    && (!table || tableOf(model, link) === table) && (overall || relation === 'all' || link.relation === relation))
    .map(link => ({key: {chunkId: link.chunk_id, definitionId: rawDefinition(link) ?? null}, group: tt(tableOf(model, link)),
      flagged: link.status === 'degraded' || link.status === 'not_processed'}));
  // Overall: one row per source, with its links counted by table.
  const perSource = processed.map(item => {
    const own = bySource.get(item.id), counts = new Map();
    own.filter(link => link.definition_id).forEach(link => counts.set(tableOf(model, link), (counts.get(tableOf(model, link)) || 0) + 1));
    return {item, counts, linked: own.filter(link => link.definition_id).length, passages: new Set(own.map(link => link.chunk_id)).size,
      review: own.filter(needsReview).length};
  }).filter(row => (!table || (table === 'No link' ? !row.linked : row.counts.has(table))) && (!review || row.review));
  const overallGraph = () => {
    const tables = ordered.filter(([name]) => name !== 'No link').map(([name]) => name);
    const top = row => Math.min(...[...row.counts.keys()].map(name => tables.indexOf(name)));
    const rows = perSource.filter(row => row.linked).sort((a, b) => top(a) - top(b));
    if (!rows.length) return <p className="pf-empty-line">{t('No source has a link yet.')}</p>;
    const height = Math.max(rows.length * 46, tables.length * 70), step = height / tables.length;
    const nodes = [...rows.map((row, index) => ({id: 's:' + row.item.id, type: 'pfNode', width: 320, height: 38, position: {x: 0, y: index * height / rows.length},
        data: {title: row.item.title, kind: 'source'}})),
      ...tables.map((name, index) => ({id: 't:' + name, type: 'pfNode', width: 210, height: 56, position: {x: 1000, y: index * step + step / 2 - 28},
        data: {title: tt(name), meta: `${counted(summary.get(name), 'link')} · ${counted(rows.filter(row => row.counts.has(name)).length, 'source')}`, kind: 'table'}}))];
    const edges = rows.flatMap(row => [...row.counts].map(([name, count]) => ({id: `e:${row.item.id}:${name}`, source: 's:' + row.item.id, target: 't:' + name, type: 'straight'})));   // counts sit on the table nodes and in the List view
    return <Flow nodes={nodes} edges={edges} nodeTypes={ctx.nodeTypes} label={t('Evidence across all sources')}
      onSelect={node => node.id.startsWith('s:') ? open(node.id.slice(2)) : (setTable(node.id.slice(2)), setView('reading'))} />;
  };
  const overallList = () => !perSource.length ? <p className="pf-empty-line">{t('No source matches these filters.')}</p> :
    <div className="pf-table-wrap pf-card"><table aria-label={t('Links by source')}><thead><tr><th>{t('Source')}</th><th>{t('Passages')}</th><th>{t('Links')}</th><th>{t('Links by table')}</th><th>{t('Needs review')}</th></tr></thead>
      <tbody>{perSource.map(row => <tr key={row.item.id}><td><button type="button" className="pf-linkish" onClick={() => { open(row.item.id); setView('reading'); }}>{row.item.title}</button></td>
        <td>{row.passages}</td><td>{row.linked}</td>
        <td>{row.linked ? [...row.counts].sort((a, b) => b[1] - a[1]).map(([name, count]) => `${tt(name)} ${count}`).join(' · ') : <span className="pf-muted">{t('No link')}</span>}</td>
        <td>{row.review || ''}</td></tr>)}</tbody></table></div>;

  const graph = () => {
    const tables = ordered.map(([name, count]) => ({name, count}));
    const nodes = [{id: 'source', type: 'pfNode', width: 220, height: 64, data: {title: source?.title, meta: counted(mine.length, 'link'), kind: 'source'}},
      ...tables.map(item => ({id: 't:' + item.name, type: 'pfNode', width: 200, height: 56,
        data: {title: tt(item.name), meta: t(item.count === 1 ? '{count} link' : '{count} links', {count: item.count}), kind: item.name === 'No link' ? 'muted' : 'table'}}))];
    const edges = tables.map(item => ({id: 'e:' + item.name, source: 'source', target: 't:' + item.name, label: String(item.count)}));
    return <Flow nodes={nodes} edges={edges} nodeTypes={ctx.nodeTypes} label={t('Evidence by table')}
      onSelect={node => { if (node.id.startsWith('t:')) { setTable(node.id.slice(2)); setView('reading'); } }} />;
  };

  return <div className="pf-page">
    <div className="pf-toolbar">
      <label className="pf-field grow">{t('Source')}<select value={current} onChange={event => open(event.target.value)}>
        <option value={ALL}>{t('All sources')} · {counted((links.data || []).filter(link => link.definition_id).length, 'link')}</option>
        {processed.map(item => <option key={item.id} value={item.id}>{item.title} · {counted(bySource.get(item.id).length, 'link')}</option>)}</select></label>
      {!overall && <label className="pf-field">{t('Relation')}<select value={relation} onChange={event => setRelation(event.target.value)}>
        <option value="all">{t('All relations')}</option>{Object.entries(RELATION).map(([value, text]) => <option key={value} value={value}>{t(text)}</option>)}</select></label>}
      <label className="pf-check"><input type="checkbox" checked={review} onChange={event => setReview(event.target.checked)} /> {t('Needs review')}</label>
      <Seg value={view} onChange={setView} options={[['graph', t('Graph')], ['reading', overall ? t('List') : t('Reading')]]} label={t('Evidence view')} />
      <ApproveAll ctx={ctx} kind="evidence_link" items={approvable} noun="links" groupWord="table"
        flaggedWord="degraded (the labeller could not finish)" onDone={saved} />
    </div>
    <div className="pf-summary" aria-label={t('Links by table')}>
      <span className="pf-muted">{overall ? t('All sources') : <>{source?.title} · <Tag>{t(dataLabel(source))}</Tag></>} · {t('{done} of {sources} processed', {done: processed.length, sources: counted(sources.length, 'source')})}{overall ? ' · ' + t('select a source to read its passages') : ''}</span>
      <div className="pf-chips"><span className="pf-muted pf-chips-label">{t('Links by table')}</span>{ordered.map(([name, count]) => <button type="button" key={name}
        className={'pf-chip' + (table === name ? ' on' : '') + (name === 'No link' ? ' muted' : '')}
        aria-pressed={table === name} onClick={() => setTable(table === name ? '' : name)}>{tt(name)} <b>{count}</b></button>)}</div>
    </div>
    {!overall && <FormRows ctx={ctx} sourceId={current} key={current} compact={view === 'graph'} />}
    {overall ? (view === 'graph' ? overallGraph() : overallList()) : view === 'graph' ? graph() : <div className={'pf-evi' + (kind && pane ? ' with-original' : '')}>
      {kind && pane && <OriginalPane ctx={ctx} sourceId={current} info={original} kind={kind} page={page} chunk={chosenChunk} seq={shownPage.seq} onHide={() => setPane(false)} />}
      <div className="pf-evi-main">
        {original && !(kind && pane) && (kind || !ctx.readOnly) && <div className="pf-original-bar">{kind
          ? <button type="button" className="button secondary small" data-original-toggle onClick={() => setPane(true)}>{t('Show original')}</button>
          : <a className="button secondary small" href={original.originalUrl} target="_blank" rel="noopener noreferrer">{t('Open original')}</a>}</div>}
        {chunks.loading && !chunks.data ? <Loading text={t('Reading the passages…')} /> : chunks.error ? <Problem text={serverText(chunks.error)} /> :
          !passages.length ? <p className="pf-empty-line">{t('No passage matches these filters.')}</p> :
          <ol className="pf-reading">{groups.map(group => group.kind === 'prose'
            ? <PassageRow key={group.item.chunk.chunk_id} ctx={ctx} model={model} chunk={group.item.chunk}
              links={group.item.links} shown={group.item.links.filter(keep)} onSaved={saved} onSelect={onPage} inText={kind === 'text'} />
            : <PassageGroup key={group.key} ctx={ctx} model={model} group={group} keep={keep} onSaved={saved} onPage={onPage}
              filtered={Boolean(table || review || relation !== 'all')} />)}</ol>}
      </div>
    </div>}
  </div>;
}
