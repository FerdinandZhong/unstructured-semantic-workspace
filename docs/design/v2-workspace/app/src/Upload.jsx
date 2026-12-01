// One uploaded file (hidden knowledge route): run Pipeline A on it, read the result as on Evidence, add it to the dataset.
// API: docs/plans/2026-11-25-v2-upload-contract.md. Nothing is stored before "Add to all evidence".
import {useEffect, useMemo, useRef, useState} from 'react';
import {buildModel, t, serverText} from './lib.js';
import {Empty, Loading, Problem} from './ui.jsx';
import {PassageRow} from './Evidence.jsx';

const isLink = link => link.definition_id && link.relation !== 'none';

export default function Upload({ctx}) {
  const id = ctx.observation;
  const model = useMemo(() => buildModel(ctx.workspace), [ctx.workspace]);
  const [upload, setUpload] = useState(null);
  const [problem, setProblem] = useState(null);      // {status, text} of a failed read
  const [action, setAction] = useState({});          // {busy, error} of a run or an add
  const [asking, setAsking] = useState(false);
  const [open, setOpen] = useState(false);          // the admin's choice for restricted readers; off unless ticked
  const [tick, setTick] = useState(0);
  const focusOn = useRef(null);                      // the element that takes focus after a user action
  const moved = useRef(null);
  const state = upload?.state;
  // The sources list holds the file before the link to Evidence shows. The add is done even if this read fails.
  const refreshed = () => ctx.sourceAdded(id).catch(() => {});

  useEffect(() => {
    if (ctx.readOnly) return;
    let live = true, timer;
    const read = () => ctx.request('/api/upload?' + new URLSearchParams({dataset: ctx.dataset, id})).then(async data => {
      if (data.state === 'added' && live) await refreshed();
      if (!live) return;
      setUpload(data); setProblem(null);
      if (data.state === 'running') timer = setTimeout(read, 1500);
    }, error => { if (live) setProblem({status: error.status, text: error.message}); });
    void read();
    return () => { live = false; clearTimeout(timer); };
  }, [ctx.dataset, id, tick]);

  // The pressed button leaves the page in each of these steps; focus moves to what replaces it.
  useEffect(() => {
    if (moved.current && focusOn.current) { focusOn.current.focus(); moved.current = null; }
  }, [state, asking]);

  async function post(path, body, done) {
    setAction({busy: true});
    try {
      const result = await ctx.request(path, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({dataset: ctx.dataset, uploadId: id, ...body})});
      moved.current = true;
      await done(result);
      setAction({});
    } catch (error) {
      if (error.status === 404) setProblem({status: 404});
      setAction({error: error.message});
    }
  }
  const run = again => post('/api/upload/link', again ? {again: true} : {}, () => {
    setUpload({...upload, state: 'running', done: 0, total: 0}); setTick(value => value + 1);
  });
  const add = () => post('/api/upload/add', open ? {openToRestricted: true} : {}, async result => {
    await refreshed();
    // the stored choice: a file added earlier keeps its choice, whatever is ticked now
    setAsking(false); setUpload({...upload, state: 'added', openToRestricted: result.openToRestricted === true});
  });

  const sources = ctx.href('ingest');
  if (ctx.readOnly) return <Empty title={t('Admin page')} text={t('Only an admin can link an uploaded file to the model.')} href={sources} action={t('Open Sources')} />;
  if (problem?.status === 404) return <Empty title={t('This upload is no longer available')}
    text={t('The server keeps an uploaded file only until it restarts. Process the file again on Sources.')} href={sources} action={t('Open Sources')} />;
  if (problem) return <><Problem text={serverText(problem.text)} />
    <div className="pf-actions"><button type="button" className="button secondary" onClick={() => setTick(tick + 1)}>{t('Try again')}</button></div></>;
  if (!upload) return <Loading text={t('Reading the uploaded file…')} />;

  const shown = state === 'linked' || state === 'added';
  const passages = shown ? upload.passages : [];
  const links = shown ? upload.links : [];
  const linked = new Set(links.filter(isLink).map(link => link.chunk_id)).size;
  const ask = () => { moved.current = true; setAsking(true); };
  const cancel = () => { moved.current = true; setAsking(false); setOpen(false); setAction({}); };

  return <div className="pf-page">
    <section className="pf-card">
      <div className="pf-card-head">
        <h2 className="pf-upload-title">{upload.source.title}</h2>
        {state !== 'added' && <div className="pf-actions">
          {(state === 'staged' || state === 'failed') && <button type="button" className="button primary" disabled={action.busy}
            onClick={() => run(state === 'failed')}>{state === 'failed' ? t('Try again') : t('Run Pipeline A')}</button>}
          {!asking && <button type="button" className="button primary" ref={state === 'linked' ? focusOn : null}
            disabled={state !== 'linked' || action.busy} onClick={ask}>{t('Add to all evidence')}</button>}
        </div>}
      </div>
      {(state === 'staged' || state === 'failed') && <p className="pf-muted">{t('Running Pipeline A splits the text into passages and links them to the model. The content of this file is sent to the configured model provider. Nothing is saved yet.')}</p>}
      {state === 'failed' && <Problem text={serverText(upload.error) || t('The run failed.')} />}
      {state === 'running' && <div className="pf-upload-run" role="status" tabIndex={-1} ref={focusOn}>
        <div className="pf-upload-status"><p>{upload.total
          ? t('Pipeline A is running: {done} of {total} passages', {done: upload.done, total: upload.total}) : t('Pipeline A is starting…')}</p>
          {upload.total > 0 && <b aria-hidden="true">{Math.floor(100 * upload.done / upload.total)}%</b>}</div>
        <progress aria-label={t('Pipeline A progress')} value={upload.total ? upload.done : undefined} max={upload.total || undefined} /></div>}
      {shown && <dl className="pf-kpis" aria-label={t('Result counts')}>{[['Passages', passages.length], ['Linked', linked], ['No link', passages.length - linked], ['Degraded', upload.degraded]]
        .map(([name, count]) => <div key={name}><dt>{t(name)}</dt><dd>{count}</dd></div>)}</dl>}
      {asking && state === 'linked' && <div className="pf-confirm" role="group" aria-label={t('Confirm add to all evidence')} tabIndex={-1} ref={focusOn}>
        <p>{t('The file and its links are saved to this dataset. The links stay proposals until a person approves them.')}</p>
        <label className="pf-open"><input type="checkbox" checked={open} disabled={action.busy} aria-describedby="pf-open-help"
          onChange={event => setOpen(event.target.checked)} /><span>{t('Restricted readers can view this file')}</span></label>
        <p className="pf-muted" id="pf-open-help">{t('Identifiers stay masked. You cannot change this after adding. To change it, remove the file and add it again.')}</p>
        <div className="pf-actions"><button type="button" className="button primary" disabled={action.busy} onClick={add}>{action.busy ? t('Saving…') : t('Confirm and add')}</button>
          <button type="button" className="button secondary" disabled={action.busy} onClick={cancel}>{t('Cancel')}</button></div></div>}
      {action.error && <Problem text={serverText(action.error)} />}
      {state === 'added' && <><p className="pf-ok" role="status" tabIndex={-1} ref={focusOn}>{t('Added to all evidence. The file is now a source of this dataset.')}</p>
        {upload.openToRestricted != null && <p className="pf-muted">{upload.openToRestricted ? t('Restricted readers can view this file.') : t('Restricted readers cannot view this file.')}</p>}
        <div className="pf-actions"><a className="button primary" href={ctx.href('evidence', 'local-' + id)}>{t('Open in Evidence')}</a></div></>}
    </section>
    {shown && !linked && <p className="pf-empty-line">{t('No passage links to the model.')}</p>}
    {shown && <ol className="pf-reading">{passages.map((passage, index) => <PassageRow key={passage.chunkId} ctx={{...ctx, readOnly: true}} model={model}
      chunk={{chunk_id: passage.chunkId, order: index, page: passage.page ?? 'None', text: passage.text}}
      links={links.filter(link => link.chunk_id === passage.chunkId)} />)}</ol>}
  </div>;
}
