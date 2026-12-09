// Administration pages (plan 2026-12-07): tracing, guardrails and models. The server's /api/admin/* routes are admin only; the guard cards have a switch (plan 2026-12-09).
import {useCallback, useEffect, useState} from 'react';
import {t} from './lib.js';
import {Tag, Loading, Problem} from './ui.jsx';

// The state of a guard check, as the tag a reader sees: [tone, text]. ok shows as green; a missing value as a dash.
export const GUARD = {ok: ['green', 'Passed'], blocked: ['red', 'Blocked'], flagged: ['amber', 'Flagged'],
  not_checked: ['amber', 'Not checked'], inactive: ['blue', 'Inactive']};
const GuardTag = ({status}) => GUARD[status] ? <Tag tone={GUARD[status][0]}>{t(GUARD[status][1])}</Tag> : <span className="pf-muted">–</span>;

// Titles of the guard cards (the same ids and titles as guardrails.CATALOG), for the chips on an Ask reply: a reader may not
// read the admin status, so the page cannot look them up.
const TITLES = {prompt_injection: 'Prompt injection', secret_request: 'Credential request', bulk_personal_data: 'Bulk personal data',
  harmful_content: 'Harmful or unsafe content', off_topic: 'Out-of-scope request', secret_leak: 'Secret in the answer',
  personal_data: 'Personal data in the answer'};
const titles = list => list.map(v => t(TITLES[v.card] || v.card)).join(', ');

// What the guards said about one Ask reply, as chips: blocked (red), flagged (amber), not checked (amber), inactive (blue);
// nothing when every check passed. "View trace" needs the tracing address and the trace id of the reply.
export function GuardChips({guard, traceId, uiUrl}) {
  const input = guard?.input?.status, output = guard?.output?.status;
  const chips = [];
  const blocked = ['input', 'output'].filter(k => guard?.[k]?.status === 'blocked');
  if (blocked.length) chips.push(['red', t('Guardrail blocked: {title}', {title: titles(blocked.flatMap(k => guard[k].violations || []))})]);
  else {
    const flagged = ['input', 'output'].filter(k => guard?.[k]?.status === 'flagged');
    if (flagged.length) chips.push(['amber', t('Guardrail flagged: {title}', {title: titles(flagged.flatMap(k => guard[k].violations || []))})]);
    if (input === 'not_checked' || output === 'not_checked') chips.push(['amber', t('Guardrail not checked')]);
    if (!chips.length && (input === 'inactive' || output === 'inactive')) chips.push(['blue', t('Guardrails inactive')]);
  }
  const trace = uiUrl && traceId;
  if (!chips.length && !trace) return null;
  return <div className="ad-guard-chips">
    {chips.map(([tone, text]) => <span key={text} className={'pf-tag ad-chip ' + tone} data-guard-chip>{text}</span>)}
    {trace && <a className="ad-trace-link" href={uiUrl} target="_blank" rel="noopener noreferrer">{t('View trace')}</a>}
    {trace && <code className="ad-trace-id">{traceId}</code>}
  </div>;
}

function useAdmin(ctx, path) {
  const [state, setState] = useState({data: null, error: ''});
  const load = useCallback(() => {
    ctx.request(path).then(data => setState({data, error: ''}), error => setState({data: null, error: error.message || String(error)}));
  }, [ctx, path]);
  useEffect(load, [load]);
  return [state, load];
}

const Head = ({title, text, children}) => <header className="ad-head"><div><h2>{title}</h2>{text && <p>{text}</p>}</div>{children}</header>;

function Tracing({ctx}) {
  const [{data: status, error}, reload] = useAdmin(ctx, '/api/admin/status');
  const [{data: runs, error: runsError}, reloadRuns] = useAdmin(ctx, '/api/admin/runs');
  if (error) return <Problem text={error} />;
  if (!status) return <Loading text={t('Loading…')} />;
  const {tracing} = status;
  const refresh = () => { reload(); reloadRuns(); };
  const KIND = {ask: t('Ask'), ingest: t('Ingest')};
  const refused = tracing.enabled && tracing.collector === 'failing';
  return <div className="pf-page ad-page" data-admin="tracing">
    <section className="panel ad-panel">
      <Head title={t('Agent run tracing')} text={tracing.enabled ? t('Each question and each file read is recorded as a run with its model calls.') : t('Tracing is off. Set V2_TRACE_DIR or PHOENIX_COLLECTOR_ENDPOINT on the server to turn it on.')}>
        <div className="ad-tools">
          {refused ? <Tag tone="red">{t('Collector refuses traces')}</Tag>
            : <Tag tone={tracing.enabled ? 'green' : 'blue'}>{tracing.enabled ? t('Collecting') : t('Not configured')}</Tag>}
          {tracing.ui_url && <a className="button secondary small" href={tracing.ui_url} target="_blank" rel="noopener noreferrer">{t('Open Phoenix')}</a>}
          <button type="button" className="button secondary small" onClick={refresh}>{t('Refresh')}</button>
        </div>
      </Head>
      <div className="panel-body ad-facts">
        {refused && <p className="ad-collector">{t('The collector did not accept the last traces. Check its address and key.')}</p>}
        <dl className="ad-kv">
          <div><dt>{t('Sent to')}</dt><dd>{tracing.targets.length ? tracing.targets.map(x => <Tag key={x}>{x === 'phoenix' ? t('Phoenix collector') : t('Trace folder')}</Tag>) : '–'}</dd></div>
          <div><dt>{t('Recorded')}</dt><dd>{tracing.content === 'full' ? t('Metadata and the text of questions, passages and replies') : t('Metadata only: ids, counts, model names and durations')}</dd></div>
        </dl>
      </div>
    </section>
    <section className="panel ad-panel">
      <Head title={t('Recent runs')} text={t('The last 24 hours, newest first.')} />
      <div className="panel-body">
        {runsError ? <Problem text={runsError} /> : !runs ? <Loading text={t('Loading…')} /> : !runs.available
          ? <p className="ad-note">{t('Run history needs a trace folder. Set V2_TRACE_DIR on the server.')}</p>
          : <>
            <div className="ad-tiles" data-tiles>
              <div className="ad-tile"><b>{runs.totals.runs.toLocaleString('en-GB')}</b><span>{t('Runs')}</span></div>
              <div className="ad-tile"><b>{runs.totals.errors.toLocaleString('en-GB')}</b><span>{t('Errors')}</span></div>
              <div className="ad-tile"><b>{runs.totals.avg_duration_ms.toLocaleString('en-GB')} ms</b><span>{t('Average duration')}</span></div>
              <div className="ad-tile"><b>{runs.totals.tokens.toLocaleString('en-GB')}</b><span>{t('Tokens')}</span></div>
            </div>
            {!runs.runs.length ? <p className="ad-note">{t('No runs in the last 24 hours.')}</p>
              : <div className="ad-table-wrap"><table className="ad-table">
                <thead><tr><th>{t('Time')}</th><th>{t('Kind')}</th><th>{t('Status')}</th><th className="num">{t('Duration')}</th><th className="num">{t('Model calls')}</th><th>{t('Input guard')}</th><th>{t('Output guard')}</th></tr></thead>
                <tbody>{runs.runs.map(r => <tr key={r.trace_id}>
                  <td>{r.time.replace('T', ' ').replace('Z', '')}</td><td>{KIND[r.kind] || r.kind}</td>
                  <td><Tag tone={r.status === 'error' ? 'red' : 'green'}>{r.status === 'error' ? t('Error') : t('OK')}</Tag></td>
                  <td className="num">{r.duration_ms.toLocaleString('en-GB')} ms</td><td className="num">{r.model_calls}</td>
                  <td><GuardTag status={r.guard_input} /></td><td><GuardTag status={r.guard_output} /></td></tr>)}</tbody>
              </table></div>}
          </>}
      </div>
    </section>
  </div>;
}

const ACTION = {block: ['red', 'Block'], flag: ['amber', 'Flag']};
const STAGE = {input: 'Input', output: 'Output'};

const SOURCE = {admin: 'Set by admin', setting: 'Deployment setting', default: 'Default'};

// One switch per card. The server keeps the choice; the card shows the state the server returns, never a guess.
function Card({card, busy, onToggle, failed}) {
  const [tone, action] = ACTION[card.action] || ['', card.action];
  const on = card.state !== 'off';
  const label = t(card.title) + ': ' + (on ? t('On') : t('Off'));
  return <article className="ad-card" data-card={card.id}>
    <div className="ad-card-top"><h3>{t(card.title)}</h3>
      <button type="button" role="switch" aria-checked={on} aria-label={label} className={'ad-switch' + (on ? ' on' : '')} disabled={busy}
        data-switch onClick={() => onToggle(card.id, !on)}><span className="ad-switch-text">{on ? t('On') : t('Off')}</span><span className="ad-switch-knob" aria-hidden="true" /></button></div>
    <p>{t(card.summary)}</p>
    <div className="ad-chips"><Tag>{t(STAGE[card.stage] || card.stage)}</Tag><Tag tone={tone}>{t(action)}</Tag></div>
    <p className="ad-source" data-source={card.source}>{t(SOURCE[card.source] || SOURCE.default)}{card.changedAt ? ' · ' + card.changedAt.replace('T', ' ').replace('Z', ' UTC') : ''}</p>
    {card.id === 'secret_leak' && <p className="ad-source">{t('The code check for configured secrets stays on.')}</p>}
    {failed && <p className="ad-error" role="alert">{failed}</p>}
    <details><summary>{t('What it checks')}</summary><p>{t(card.definition)}</p></details>
  </article>;
}

function Guardrails({ctx}) {
  const [{data: loaded, error}] = useAdmin(ctx, '/api/admin/status');
  const [saved, setSaved] = useState(null);
  const [busy, setBusy] = useState('');
  const [failed, setFailed] = useState({});
  const status = saved || loaded;
  if (error && !status) return <Problem text={error} />;
  if (!status) return <Loading text={t('Loading…')} />;
  const {guardrails} = status;
  const toggle = (card, on) => {
    setBusy(card); setFailed({});
    ctx.request('/api/admin/guard-cards', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({card, on})})
      .then(setSaved, e => setFailed({[card]: e.message || String(e)})).finally(() => setBusy(''));
  };
  return <div className="pf-page ad-page" data-admin="guardrails">
    {guardrails.choicesUnavailable && <p className="ad-banner" role="status" data-choices-unavailable>{t('Saved admin choices could not be read. The deployment setting applies until the store is back.')}</p>}
    {guardrails.active
      ? <section className="panel ad-panel"><Head title={t('Guard model')} text={t('One model reads each question and each reply against the cards below.')}>
          <div className="ad-tools"><code className="ad-code">{guardrails.model}</code><Tag tone="green">{t('Active')}</Tag></div></Head></section>
      : <p className="ad-banner" role="status">{t('Guardrails are inactive. The server sets V2_GUARD_MODEL to turn them on.')}</p>}
    {['input', 'output'].map(stage => <section className="panel ad-panel" key={stage} data-stage={stage}>
      <Head title={t(STAGE[stage])} text={stage === 'input' ? t('Checked before the answer runs.') : t('Checked before the answer is sent.')} />
      <div className="panel-body ad-cards">{guardrails.cards.filter(c => c.stage === stage).map(c => <Card key={c.id} card={c} busy={busy !== ''} failed={failed[c.id]} onToggle={toggle} />)}</div>
    </section>)}
    {guardrails.unknown_cards?.length > 0 && <p className="ad-banner" role="status" data-unknown-cards>{t('Unknown card ids in V2_GUARD_CARDS_OFF: {ids}', {ids: guardrails.unknown_cards.join(', ')})}</p>}
    <p className="pf-muted">{t('If the guard fails, the answer is returned and marked not checked.')}</p>
  </div>;
}

const ROLE = {chat: 'Chat', ocr: 'OCR', transcribe: 'Transcription', embed: 'Embeddings'};
const USE = {interpreter: 'Interpreter', shortlist: 'Shortlist', decision: 'Decision', answer: 'Answer', 'ask verify': 'Ask verify',
  'ask agent': 'Ask agent', guard: 'Guard', ocr: 'OCR', transcription: 'Transcription', embeddings: 'Embeddings'};

function Role({ctx, item, embedding}) {
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const test = () => {
    setBusy(true); setResult(null);
    ctx.request('/api/admin/models/test', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({role: item.role})})
      .then(setResult, error => setResult({ok: false, detail: error.message || 'Error'})).finally(() => setBusy(false));
  };
  return <article className="ad-card ad-role" data-role={item.role}>
    <div className="ad-card-top"><h3>{t(ROLE[item.role] || item.role)}</h3><Tag tone={item.key === 'saved' ? 'green' : 'amber'}>{item.key === 'saved' ? t('API key saved') : t('No API key')}</Tag></div>
    <dl className="ad-kv">
      <div><dt>{t('Address')}</dt><dd>{['Mistral (default)', 'invalid address setting'].includes(item.address) ? t(item.address) : item.address}</dd></div>
      <div><dt>{t('Models')}</dt><dd className="ad-models">{item.models.map(m => <span key={m.use}><i>{t(USE[m.use] || m.use)}</i> <code>{m.model === 'default' ? t('default') : m.model === 'not set' ? t('not set') : m.model}</code></span>)}</dd></div>
      {item.role === 'embed' && <div><dt>{t('Dimension')}</dt><dd>{typeof embedding.dimension === 'number' ? embedding.dimension.toLocaleString('en-GB') : t('invalid setting')}</dd></div>}
    </dl>
    {item.role === 'embed' && <p className="pf-muted">{t('A changed embedding model needs a new index.')}</p>}
    <div className="ad-test"><button type="button" className="button secondary small" onClick={test} disabled={busy}>{t('Test')}</button>
      {busy && <span className="pf-muted" role="status">{t('Testing…')}</span>}
      {result && <span role="status"><Tag tone={result.ok ? 'green' : 'red'}>{result.ok ? t('OK') : t('Failed')}</Tag>{!result.ok && <span className="pf-muted"> {result.detail}</span>}</span>}</div>
  </article>;
}

function Models({ctx}) {
  const [{data: status, error}] = useAdmin(ctx, '/api/admin/status');
  if (error) return <Problem text={error} />;
  if (!status) return <Loading text={t('Loading…')} />;
  return <div className="pf-page ad-page" data-admin="models">
    <p className="pf-muted">{t('Where each kind of model call goes. Read only: the server settings decide.')}</p>
    <div className="ad-roles">{status.models.map(item => <Role key={item.role} ctx={ctx} item={item} embedding={status.embedding} />)}</div>
  </div>;
}

export const AdminTracing = Tracing;
export const AdminGuardrails = Guardrails;
export const AdminModels = Models;
