// Concepts, Ontology lens: what the catalog build added to the given ontology, from the approved concepts. The given
// semantic model and ontology are never changed here. List: a table of the added entity types and links. Graph: the canvas
// of step 2's Ontology tab, given parts quiet and added parts highlighted. Data: GET /api/catalog-ontology.
import {useEffect, useMemo, useState} from 'react';
import {getCatalogOntology, useLoad, shortSource, counted, t, serverText} from './lib.js';
import Flow from './Flow.jsx';
import {Empty, Tag, Loading, Problem} from './ui.jsx';

const FILES = [['ontology', 'Ontology file'], ['model-mapping', 'Model mapping file'], ['evidence-mapping', 'Evidence mapping file']];
const plain = text => String(text || '').replace(/^#+\s*/gm, '');

// A phone is too narrow for the canvas: the list shows the same additions.
function usePhone() {
  const query = window.matchMedia?.('(max-width: 640px)');
  const [phone, setPhone] = useState(Boolean(query?.matches));
  useEffect(() => {
    if (!query) return undefined;
    const change = event => setPhone(event.matches);
    query.addEventListener('change', change);
    return () => query.removeEventListener('change', change);
  }, []);
  return phone;
}

function Passages({ctx, items}) {
  const sources = new Map((ctx.workspace.sources || []).map(item => [item.id, item]));
  return <ul className="pf-evidence">{items.map((item, index) => <li key={item.chunkId + index}>
    <p className="pf-muted">{sources.get(item.sourceId)?.title || shortSource(item.sourceId)}</p>
    <p className="pf-quote open">{plain(item.quote) || t('Passage withheld for this account.')}</p>
    <a className="text-link" href={ctx.href('evidence', shortSource(item.sourceId) + '/' + item.chunkId)}>{t('Open in Evidence')}</a></li>)}</ul>;
}

// What is behind an added entity type or link: the concepts it came from, and whether documents state it.
function Behind({ctx, labels, selection}) {
  if (!selection) return <p className="pf-muted">{t('Select a row to see the passages behind it.')}</p>;
  const links = selection.kind === 'link' ? [selection] : selection.links;
  const came = selection.concepts.map(id => labels.get(id) || id);
  return <>
    <div className="pf-side-head"><h2>{selection.title}</h2><Tag tone={selection.mark === 'added' ? 'blue' : ''}>{t(selection.mark === 'added' ? 'Added' : 'Given')}</Tag></div>
    {came.length > 0 && <p className="pf-muted">{t('Came from: {list}', {list: came.join(t(', '))})}</p>}
    {selection.kind === 'link' && <p className="pf-prose" data-onto-basis>{selection.basis === 'stated'
      ? t('Documents state this link.') : selection.mark === 'added' ? t('This link comes from structure: a key or a reference. No passage states it.') : t('This link is in the given ontology.')}</p>}
    {links.filter(link => link.mark === 'added').map(link => <section key={link.name}>
      {selection.kind !== 'link' && <h3><code>{link.name}</code> · {link.basis === 'stated' ? t('Stated by documents') : t('Structure')}</h3>}
      {link.evidence.length ? <Passages ctx={ctx} items={link.evidence} /> : selection.kind !== 'link' && <p className="pf-muted">{t('No passage. It comes from a key or a reference.')}</p>}
    </section>)}
  </>;
}

function Graph({ctx, data, labels, selected, setSelected}) {
  const entities = data.entityTypes, names = new Set(entities.map(item => item.name));
  const graph = useMemo(() => {
    const nodes = entities.map(item => ({id: item.name, type: 'pfEntity', width: 230, height: 60,
      data: {title: item.name, mapped: true, quiet: item.mark === 'given', added: item.mark === 'added',
        meta: item.mark === 'added' ? `${t('Added')} · ${counted(item.concepts.length, 'concept')}` : t('Given')}}));
    const edges = entities.flatMap(item => item.relationships.filter(r => names.has(r.target)).map(r => ({
      id: `${item.name}>${r.target}:${r.name}`, source: item.name, target: r.target, label: r.name,
      style: r.mark === 'given' ? {stroke: '#c3cad8', strokeWidth: 1} :
        r.basis === 'stated' ? {stroke: 'var(--accent)', strokeWidth: 2.4} : {stroke: 'var(--accent)', strokeOpacity: .45, strokeWidth: 1.4, strokeDasharray: '5 4'}})));
    return {nodes, edges};
  }, [data]);
  const entity = entities.find(item => item.name === selected);
  const selection = entity && {kind: 'entity', title: entity.name, mark: entity.mark, concepts: entity.concepts, links: entity.relationships};
  return <div className="pf-split wide">
    <div data-onto-added-graph className="pf-onto">
      <Flow nodes={graph.nodes} edges={graph.edges} nodeTypes={ctx.nodeTypes} onSelect={node => setSelected(node.id)} fitMinZoom={0.6} ranksep={60} nodesep={16}
        label={t('Added ontology diagram')} />
    </div>
    <aside className="pf-side" aria-label={t('Behind the selection')} data-onto-evidence>
      <Behind ctx={ctx} labels={labels} selection={selection} />
    </aside>
  </div>;
}

function Table({ctx, data, labels, selected, setSelected}) {
  const mark = new Map([...data.entityTypes, ...data.valueTypes].map(item => [item.name, item.mark]));
  const rows = data.entityTypes.filter(item => item.mark === 'added').flatMap(entity => {
    const links = entity.relationships.filter(r => r.mark === 'added');
    const attaches = [...new Set(links.filter(r => mark.has(r.target) && r.entity).map(r => r.target))];
    return [{key: entity.name, kind: 'entity', title: entity.name, mark: 'added', concepts: entity.concepts, links: entity.relationships,
      attaches, values: [], stated: links.filter(r => r.basis === 'stated').length}, ...links.map(r => ({
      key: `${entity.name}.${r.name}`, kind: 'link', title: `${entity.name}.${r.name}`, mark: 'added', concepts: r.concepts, basis: r.basis,
      evidence: r.evidence, links: [r], attaches: r.entity ? [r.target] : [], values: r.entity ? [] : [r.target]}))];
  });
  const selection = rows.find(row => row.key === selected);
  return <div className="pf-split wide">
    <div className="pf-table-wrap">
      <table className="pf-table" data-onto-added-table>
        <thead><tr><th scope="col">{t('Name')}</th><th scope="col">{t('Kind')}</th><th scope="col">{t('Attaches to')}</th>
          <th scope="col">{t('Came from')}</th><th scope="col">{t('Evidence')}</th><th scope="col">{t('Value types')}</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.key} className={row.key === selected ? 'on' : ''} data-onto-row={row.kind}>
          <th scope="row"><button type="button" className="pf-linkish" aria-pressed={row.key === selected} onClick={() => setSelected(row.key)}>{row.title}</button></th>
          <td data-label={t('Kind')}>{t(row.kind === 'entity' ? 'Entity type' : 'Link')}</td>
          <td data-label={t('Attaches to')}>{row.attaches.length ? row.attaches.map(name => <span key={name} className="pf-attach">{name} <Tag tone={mark.get(name) === 'added' ? 'blue' : ''}>{t(mark.get(name) === 'added' ? 'Added' : 'Given')}</Tag></span>) : '—'}</td>
          <td data-label={t('Came from')}>{row.concepts.length ? row.concepts.map(id => labels.get(id) || id).join(t(', ')) : '—'}</td>
          <td data-label={t('Evidence')}>{row.kind === 'entity' ? (row.stated ? counted(row.stated, 'stated link') : '—') :
            row.basis === 'stated' ? counted(row.evidence.length, 'passage') : <Tag>{t('Structure')}</Tag>}</td>
          <td data-label={t('Value types')}>{row.values.length ? row.values.map(name => <span key={name} className="pf-attach">{name}{mark.get(name) === 'added' && <> <Tag tone="blue">{t('Added')}</Tag></>}</span>) : '—'}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <aside className="pf-side" aria-label={t('Behind the selection')} data-onto-evidence>
      <Behind ctx={ctx} labels={labels} selection={selection} />
    </aside>
  </div>;
}

export default function ConceptsOntology({ctx, view, concepts, stamp}) {
  const loaded = useLoad(() => getCatalogOntology(ctx), [ctx.dataset, stamp]);
  const [selected, setSelected] = useState('');
  const phone = usePhone();
  const labels = useMemo(() => new Map(concepts.map(item => [item.id, item.label])), [concepts]);
  if (loaded.error) return <Problem text={serverText(loaded.error)} />;
  if (loaded.loading && !loaded.data) return <Loading text={t('Reading the ontology…')} />;
  const data = loaded.data, counts = data.counts;
  const state = (name, title, text, extra) => <section className="pf-empty" data-onto-state={name}><h2>{title}</h2><p>{text}</p>{extra}</section>;
  if (data.status === 'no-foundation') return state('no-foundation', t('No given ontology'),
    t('This dataset has no given ontology, so the build has nothing to add to. Add the ontology and its model mapping to the dataset, then build the catalog again.'));
  if (data.status === 'none') return state('none', t('No ontology built yet'),
    t('Approve concepts, then build the catalog. The build adds new entity types and links to the given ontology from the approved concepts.'));
  if (data.status === 'empty') return state('empty', t('The build added nothing'),
    t('No concept is approved, so the build added nothing. Approve concepts, then build the catalog again.'));
  if (data.status === 'rejected') return state('rejected', t('The ontology build was rejected'),
    t('The catalog was built without an ontology, and the given ontology is unchanged. The reasons are listed here. Build the catalog again; if the reasons stay, report them.'),
    <ul className="pf-plain">{data.reasons.map(reason => <li key={reason}><code>{serverText(reason)}</code></li>)}</ul>);
  if (!counts.addedEntityTypes && !counts.addedLinks) return state('nothing', t('The build added nothing'),
    t('The approved concepts did not add an entity type or a link. The given ontology is unchanged.'));
  const shown = phone && view === 'graph' ? 'list' : view;
  return <div className="pf-onto-added">
    <div className="pf-onto-info">
      <p className="pf-muted" data-onto-counts>{[t('{count} given', {count: counts.givenEntityTypes}), counted(counts.addedEntityTypes, 'added entity type'),
        counted(counts.addedLinks, 'added link')].join(' · ')} · {t('{stated} stated by documents, {structure} from structure', {stated: counts.statedLinks, structure: counts.structureLinks})}</p>
      {data.canDownload && <p className="pf-downloads" data-onto-download><span className="pf-muted">{t('Download')}</span>{FILES.map(([file, label]) =>
        <a key={file} className="button secondary small" download href={'/api/catalog-ontology/download?' + new URLSearchParams({dataset: ctx.dataset, file})}>{t(label)}</a>)}</p>}
    </div>
    <p className="pf-muted" data-onto-note>{t('The given semantic model and ontology are not changed here. The highlighted entity types and links are added from approved concepts.')}{' '}
      <a className="text-link" href={ctx.href('model', 'ontology')}>{t('Open the given ontology (step 2)')}</a></p>
    {shown === 'graph' && <p className="pf-legend" data-onto-legend><span><i className="pf-swatch given-part" />{t('Given')}</span><span><i className="pf-swatch added" />{t('Added entity type')}</span>
      <span><i className="pf-line stated" />{t('Stated by documents')}</span><span><i className="pf-line structure" />{t('Structure')}</span></p>}
    {phone && view === 'graph' && <p className="pf-muted" data-onto-phone-note>{t('The graph needs a wider screen. The list shows the same additions.')}</p>}
    {shown === 'graph' ? <Graph ctx={ctx} data={data} labels={labels} selected={selected} setSelected={setSelected} />
      : <Table ctx={ctx} data={data} labels={labels} selected={selected} setSelected={setSelected} />}
  </div>;
}
