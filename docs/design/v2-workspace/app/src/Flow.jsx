// One React Flow canvas with dagre layout. Data owns the graph; React Flow only projects it (drag moves stay local).
import {useEffect, useMemo, useRef} from 'react';
import {ReactFlow, ReactFlowProvider, Background, Controls, MarkerType, BaseEdge, useNodesState, useEdgesState, useReactFlow} from '@xyflow/react';
import dagre from '@dagrejs/dagre';
import {t} from './lib.js';

export function layout(nodes, edges, {direction = 'LR', ranksep = 90, nodesep = 36} = {}, routes = null) {
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({rankdir: direction, ranksep, nodesep, marginx: 20, marginy: 20});
  graph.setDefaultEdgeLabel(() => ({}));
  nodes.forEach(node => graph.setNode(node.id, {width: node.width, height: node.height}));
  edges.forEach(edge => graph.setEdge(edge.source, edge.target));
  dagre.layout(graph);
  if (routes) edges.forEach(edge => { routes[edge.id] = (graph.edge(edge.source, edge.target)?.points || []).slice(1, -1); });
  return nodes.map(node => {
    const at = graph.node(node.id);
    return {...node, position: {x: at.x - node.width / 2, y: at.y - node.height / 2},
      style: {width: node.width, height: node.height}};
  });
}

// A line through the bend points dagre routed between the ranks, so it runs around the nodes rather than behind them.
// The ends follow the handles, so a dragged node keeps its lines attached.
function RoutedEdge({id, sourceX, sourceY, targetX, targetY, data, markerEnd, style, interactionWidth}) {
  const points = [{x: sourceX, y: sourceY}, ...(data?.points || []), {x: targetX, y: targetY}];
  let path = `M ${points[0].x},${points[0].y}`;
  for (let i = 1; i < points.length - 1; i++) {
    const mid = {x: (points[i].x + points[i + 1].x) / 2, y: (points[i].y + points[i + 1].y) / 2};
    path += ` Q ${points[i].x},${points[i].y} ${mid.x},${mid.y}`;
  }
  path += ` L ${targetX},${targetY}`;
  return <BaseEdge id={id} path={path} markerEnd={markerEnd} style={style} interactionWidth={interactionWidth} />;
}
const edgeTypes = {routed: RoutedEdge};

function Canvas({nodes, edges, nodeTypes, onSelect, onSelectEdge, routed = false, direction, nodesep, ranksep, label, className = '', fitMinZoom, focus}) {
  // Nodes that arrive with a position keep it (a clustered layout); otherwise dagre places them.
  const [laid, routes] = useMemo(() => {
    const routes = routed ? {} : null;
    return [nodes.every(node => node.position) ? nodes.map(node => ({...node, style: {width: node.width, height: node.height}}))
      : layout(nodes, edges, {direction, nodesep, ranksep}, routes), routes];
  }, [nodes, edges, direction, nodesep, ranksep, routed]);
  const styled = useMemo(() => edges.map(edge => ({
    ...edge, markerEnd: {type: MarkerType.ArrowClosed, width: 16, height: 16},
    labelBgPadding: [4, 2], labelBgBorderRadius: 3, interactionWidth: 14,
    ...(routes?.[edge.id] ? {type: 'routed', data: {...edge.data, points: routes[edge.id]}} : {})
  })), [edges, routes]);
  const [rfNodes, setNodes, onNodesChange] = useNodesState(laid);
  const [rfEdges, setEdges, onEdgesChange] = useEdgesState(styled);
  const flow = useReactFlow();
  const box = useRef(null);
  // The library writes the English label of its own control buttons; set them in the page language once mounted.
  useEffect(() => {
    const label = (selector, text) => box.current?.querySelectorAll(selector).forEach(el => { el.setAttribute('title', text); el.setAttribute('aria-label', text); });
    label('.react-flow__controls-zoomin', t('zoom in')); label('.react-flow__controls-zoomout', t('zoom out')); label('.react-flow__controls-fitview', t('fit view'));
    box.current?.querySelector('.react-flow__controls')?.setAttribute('aria-label', t('React Flow controls'));
  }, []);
  // A graph too wide for the readable zoom (fitMinZoom) shows a window of whole columns (left to right ranks), so no
  // card is cut by the edge; the lines leaving the view say there is more to pan to. `win` keeps that window.
  // ponytail: assumes a left-to-right layout whose height fits at that zoom; a taller graph is still cut at the bottom.
  const win = useRef(null);
  const still = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const showColumns = (first, duration = 0) => {
    const {zoom, starts, y, pad} = win.current;
    flow.setViewport({x: pad - starts[first] * zoom, y, zoom}, {duration});
  };
  useEffect(() => { setNodes(laid); setEdges(styled); const timer = setTimeout(() => {
    win.current = null;
    flow.fitView({padding: 0.12, maxZoom: 1, minZoom: fitMinZoom});
    if (fitMinZoom && flow.getViewport().zoom <= fitMinZoom + 1e-3 && box.current) {
      const {width: W, height: H} = box.current.getBoundingClientRect(), pad = 16;
      const top = Math.min(...laid.map(n => n.position.y)), height = Math.max(...laid.map(n => n.position.y + n.height)) - top;
      const starts = [...new Set(laid.map(n => n.position.x))].sort((a, b) => a - b);
      const right = k => Math.max(...laid.filter(n => n.position.x < starts[k]).map(n => n.position.x + n.width));
      let zoom = fitMinZoom, count = 1;
      for (let k = starts.length - 1; k > 0; k--) {   // the most columns that still fit at or above the readable zoom
        const z = Math.min(1, (W - 2 * pad) / (right(k) - starts[0]));
        if (z >= fitMinZoom) { zoom = z; count = k; break; }
      }
      win.current = {zoom, starts, count, pad, first: 0, y: Math.max(pad, (H - height * zoom) / 2) - top * zoom};
      showColumns(0);
    }
  }, 60); return () => clearTimeout(timer); }, [laid, styled]);
  // Node ids to bring into view (a selection, then what it links to): the column window moves by whole columns.
  // No animation when the reader asks for reduced motion.
  const focusKey = (focus || []).join('|');
  useEffect(() => {
    if (!focus?.length) return;
    const w = win.current;
    if (!w) return;   // the whole graph is in view already
    const cols = laid.filter(n => focus.includes(n.id)).map(n => w.starts.indexOf(n.position.x));
    const lo = Math.min(...cols), hi = Math.max(...cols);
    // They fit in the window: the smallest move that shows them all. Else the window starts at the first node's column.
    const own = w.starts.indexOf(laid.find(n => n.id === focus[0])?.position.x);
    w.first = hi - lo + 1 <= w.count ? Math.min(Math.max(w.first, hi - w.count + 1), lo) : Math.min(own, w.starts.length - w.count);
    showColumns(w.first, still() ? 0 : 300);
  }, [focusKey]);
  // Focusing a node (Tab) makes the browser scroll the clipped canvas box itself, which shifts every card off its place;
  // the library pans the view instead, so the box always stays at its origin.
  return <div className={'pf-canvas ' + className} role="region" aria-label={label} ref={box}
    onScrollCapture={event => { if (event.target.scrollLeft || event.target.scrollTop) event.target.scrollTo(0, 0); }}>
    <ReactFlow nodes={rfNodes} edges={rfEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
      onNodeClick={(_, node) => onSelect?.(node)} onEdgeClick={onSelectEdge ? (_, edge) => onSelectEdge(edge) : undefined} fitView fitViewOptions={{padding: 0.12, maxZoom: 1, minZoom: fitMinZoom}} minZoom={0.15} maxZoom={2} nodesConnectable={false}
      proOptions={{hideAttribution: true}}>
      <Background gap={20} size={1} color="#e3e7ef" />
      <Controls showInteractive={false} position="bottom-right" />
    </ReactFlow>
  </div>;
}

export default function Flow(props) {
  return <ReactFlowProvider><Canvas {...props} /></ReactFlowProvider>;
}
