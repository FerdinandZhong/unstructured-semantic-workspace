// "Approve all": one confirm dialog that states exactly what is approved, then one request (one transaction).
// items: [{key, group, flagged}] — key is what the server route takes for one item.
// waiting: [key] — concepts that wait for more documents (the gate). The button never counts them; an admin may tick
// "Also approve" in the dialog, and the request then says overrideGates (the server marks each as approved before the gate).
import {useState} from 'react';
import {Confirm} from './ui.jsx';
import {t, tn, serverText} from './lib.js';

export default function ApproveAll({ctx, kind, items, noun, groupWord, flaggedWord, waiting = [], onDone}) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState({});
  const [early, setEarly] = useState(false);
  if (ctx.readOnly) return null;
  const groups = new Map();
  items.forEach(item => groups.set(item.group, (groups.get(item.group) || 0) + 1));
  const flagged = items.filter(item => item.flagged).length;
  const total = items.length + (early ? waiting.length : 0);
  async function approve() {
    setState({busy: true});
    try {
      const out = await ctx.request('/api/catalog-correction/approve-all', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({dataset: ctx.dataset, kind, items: [...items.map(item => item.key), ...waiting], ...(early ? {overrideGates: true} : {})})});
      setOpen(false);
      setState({message: t('Approved {count}.', {count: out.approved}) + (out.beforeGate ? ' ' + t('{count} of them before the gate.', {count: out.beforeGate}) : '')
        + (out.skipped.approved ? ' ' + t('{count} were already approved.', {count: out.skipped.approved}) : '')
        + (out.skipped.waiting ? ' ' + t(out.skipped.waiting === 1 ? '{count} candidate waits for more documents and was not approved.' : '{count} candidates wait for more documents and were not approved.', {count: out.skipped.waiting}) : '')
        + (out.skipped.identity ? ' ' + t('{count} were skipped: they identify a customer and are approved one at a time.', {count: out.skipped.identity}) : '')});
      onDone(); ctx.refreshSteps?.();
    } catch (error) { setState({error: error.message}); }
  }
  const nothing = !items.length;
  return <>
    <button type="button" className="button primary small" disabled={!items.length && !waiting.length} data-approve-all
      onClick={() => { setState({}); setEarly(false); setOpen(true); }}>{t('Approve all {noun}', {noun: t(noun)})}{items.length ? ` · ${items.length}` : ''}</button>
    {state.message && <span className="pf-ok" role="status" data-approve-done>{state.message}</span>}
    {open && <Confirm title={nothing && !early ? t('Nothing to approve') : t('Approve {count} {noun}?', {count: total, noun: t(noun)})} onClose={() => setOpen(false)} actions={<>
      <button type="button" className="button primary" disabled={state.busy || !total} onClick={approve} data-approve-confirm>{state.busy ? t('Approving…') : t('Approve {count}', {count: total})}</button>
      <button type="button" className="button secondary" disabled={state.busy} onClick={() => setOpen(false)}>{t('Cancel')}</button></>}>
      {nothing ? <p data-approve-count>{t('Nothing can be approved without the override.')}</p> : <>
        <p data-approve-count>{tn('This approves {count} {noun} that are shown and not yet reviewed.', {count: <strong>{items.length}</strong>, noun: t(noun)})}</p>
        <p className="pf-muted">{tn('By {group}: {list}', {group: t(groupWord), list: <span data-approve-groups>{[...groups].sort((a, b) => b[1] - a[1]).map(([name, count]) => `${name} ${count}`).join(' · ')}</span>})}</p>
        <p className="pf-muted" data-approve-flagged>{t(flagged === 1 ? '{count} of them is flagged {flag}.' : '{count} of them are flagged {flag}.', {count: flagged, flag: t(flaggedWord)})}</p></>}
      {waiting.length > 0 && <div className="pf-override">
        <label className="pf-open"><input type="checkbox" checked={early} onChange={event => setEarly(event.target.checked)} data-approve-override />
          <span>{t(waiting.length === 1 ? 'Also approve {count} candidate that waits for more documents' : 'Also approve {count} candidates that wait for more documents', {count: waiting.length})}</span></label>
        <p className="pf-muted" data-approve-waiting>{t('These terms are stated in fewer documents than the rule asks for. Each one is marked "Approved before the gate" with your name and the time.')}</p></div>}
      <p className="pf-muted">{t('Rejected items are never changed. Each approval is recorded with your name and can be edited later.')}</p>
      {state.error && <p className="pf-error" role="alert">{serverText(state.error)}</p>}
    </Confirm>}
  </>;
}
