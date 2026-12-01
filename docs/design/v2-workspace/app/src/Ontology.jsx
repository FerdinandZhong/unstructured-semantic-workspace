// Ontology (OF-46): the given ontology of the structured data, read-only. One node per entity type, a line per
// relationship between entity types; the side panel shows identity, value relationships and the mapped model fields.
import {useMemo, useState} from 'react';
import {Handle, Position} from '@xyflow/react';
import {buildModel, useLoad, counted, t, serverText} from './lib.js';
import Flow from './Flow.jsx';
import {Empty, Tag, Loading, Problem} from './ui.jsx';

// Same size and type as a table card of the Semantic model canvas; an entity type without a table is dashed.
export function EntityNode({data, selected}) {
  // The Concepts step draws the same card: a given entity type quiet, one the build added highlighted.
  return <div className={'pf-table-node' + (data.mapped ? '' : ' unbound') + (data.added ? ' added' : '') + (data.quiet ? ' given-part' : '') + (selected ? ' selected' : '')}
    data-node-kind="entity" data-quiet={data.quiet ? '' : undefined}>
    <Handle type="target" position={Position.Left} />
    <div className="pf-table-head"><strong>{data.title}</strong>
      <span>{data.mapped ? data.meta : data.note || <span data-unmapped>{t('No table')}</span>}</span></div>
    <Handle type="source" position={Position.Right} />
  </div>;
}

export default function Ontology({ctx}) {
  const model = useMemo(() => buildModel(ctx.workspace), [ctx.workspace]);
  const view = useLoad(() => ctx.request('/api/ontology?' + new URLSearchParams({dataset: ctx.dataset})), [ctx.dataset]);
  const [selected, setSelected] = useState('');
  const entities = view.data?.entities || [];
  const tableLabel = name => model.tables.get(name)?.label || name;
  const fieldLabel = ref => {
    const [table, column] = ref.split('.');
    return model.tables.get(table)?.fields.find(field => field.column === column)?.label || ref;
  };
  // The graph does not depend on the selection, so selecting never re-lays or re-fits the canvas.
  const graph = useMemo(() => {
    const known = new Set(entities.map(e => e.name));
    const nodes = entities.map(e => ({id: e.name, type: 'pfEntity', width: 230, height: 60,
      data: {title: e.name, mapped: e.tables.length > 0, meta: e.tables.map(tableLabel).join(', ')}}));
    const edges = entities.flatMap(e => [
      ...e.relationships.filter(r => r.entity && known.has(r.target))
        .map(r => ({id: `${e.name}>${r.target}:${r.name}`, source: e.name, target: r.target, label: r.name})),
      ...e.extends.filter(p => known.has(p))
        .map(p => ({id: `${e.name}>${p}:^`, source: e.name, target: p, label: t('extends'), style: {strokeDasharray: '4 3'}}))]);
    return {nodes, edges};
  }, [view.data, model]);
  if (view.error) return <Problem text={serverText(view.error)} />;
  if (view.loading && !view.data) return <Loading text={t('Reading the ontology…')} />;
  if (view.data?.empty) return <Empty title={t('No ontology')} text={t('No ontology is given for this dataset.')} />;

  const entity = entities.find(e => e.name === selected);
  const links = entity ? entity.relationships.filter(r => r.entity) : [];
  const values = entity ? entity.relationships.filter(r => !r.entity) : [];
  const fields = r => r.fields.length ? r.fields.map(fieldLabel).join(', ') : t('Not mapped');
  // Edge labels show on hover, and for the selected entity type's own lines (CSS below; ids are "source>target:name").
  const lit = entity ? `.pf-onto [data-testid^="rf__edge-${CSS.escape(entity.name)}>"], .pf-onto [data-testid*=">${CSS.escape(entity.name)}:"]` : '';
  const keys = event => {
    const id = event.target.closest?.('.react-flow__node')?.dataset.id;
    if ((event.key === 'Enter' || event.key === ' ') && id) { event.preventDefault(); setSelected(id); }
    if (event.key === 'Escape' && selected) setSelected('');
  };
  const rel = r => <li key={r.name}>
    <p className="pf-rel">{r.sentence || r.name}</p>
    <p className="pf-muted"><code>{r.name}</code>{r.multiplicity ? ` · ${r.multiplicity}` : ''}{!r.sentence && <> · <Tag>{r.target}</Tag></>}
      {r.entity && <> · <button type="button" className="pf-linkish" onClick={() => setSelected(r.target)}>{t('Open {label}', {label: r.target})}</button></>}</p>
    <p className="pf-muted">{t('Model field: {field}', {field: fields(r)})}</p>
    {r.description && <p className="pf-muted">{r.description}</p>}</li>;
  return <div className="pf-page pf-onto" data-ontology onKeyDown={keys}>
    {lit && <style>{`${lit} { --pf-edge-label: 1; } ${lit.split(', ').map(s => s + ' path').join(', ')} { stroke: var(--accent); stroke-width: 1.6; }`}</style>}
    <div className="pf-onto-info">
      <p className="pf-muted">{t('{name} · version {version}', {name: view.data.name, version: view.data.version})} · {counted(entities.length, 'entity type')} · {t('The ontology is a given input. It is read-only here.')}</p>
      <p className="pf-legend" aria-hidden="true"><span><i className="pf-swatch" />{t('Bound to a table')}</span><span><i className="pf-swatch unbound" />{t('In the ontology, not bound to a table')}</span></p>
    </div>
    <div className="pf-split wide">
      <Flow nodes={graph.nodes} edges={graph.edges} nodeTypes={ctx.nodeTypes} onSelect={node => setSelected(node.id)} fitMinZoom={0.6} ranksep={60} nodesep={16}
        focus={entity ? [entity.name, ...links.map(r => r.target), ...entity.extends].filter(id => entities.some(e => e.name === id)) : null} label={t('Ontology diagram')} />
      <aside className="pf-side pf-onto-side" aria-label={entity ? t('Selected entity type') : t('Ontology')} data-ontology-entity>
        {entity ? <>
          <div className="pf-side-head"><h2>{entity.name}</h2>
            <button type="button" className="button secondary small" onClick={() => setSelected('')}>{t('Close')}</button></div>
          {!entity.tables.length && <Tag tone="amber">{t('No table: in the ontology only')}</Tag>}
          {entity.description && <p className="pf-prose">{entity.description}</p>}
          <dl className="pf-kv">
            <div><dt>{t('Identity')}</dt><dd>{entity.identity.join(', ') || '—'}</dd></div>
            <div><dt>{t('Table')}</dt><dd>{entity.tables.map(tableLabel).join(', ') || '—'}</dd></div>
            {entity.extends.length > 0 && <div><dt>{t('Extends')}</dt><dd>{entity.extends.join(', ')}</dd></div>}</dl>
          {links.length > 0 && <><h3>{t('Relationships to entity types')}</h3><ul className="pf-plain pf-rels">{links.map(rel)}</ul></>}
          {values.length > 0 && <><h3>{t('Value relationships')}</h3><ul className="pf-plain pf-rels">{values.map(rel)}</ul></>}
        </> : <>
          <div className="pf-side-head"><h2>{t('Ontology')}</h2></div>
          <p className="pf-muted">{t('Select an entity type to see its identity, relationships and mapped model fields.')}</p>
        </>}
      </aside>
    </div>
  </div>;
}
