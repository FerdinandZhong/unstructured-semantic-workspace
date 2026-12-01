// Pure helper of Evidence.jsx (no React), so a unit test can run it with node: tests_v2/test_passage_groups.py.
// Display-only grouping (OF-45). Pipeline A cuts a table into a "## <section> · 第N行: ..." (or "Row N") heading and one
// "header: value" field passage per filled cell; a form gives field passages without headings. Consecutive passages
// of one table show as one table, a run of form fields as a label and value list. Each cell stays its own passage.
// A row heading names the row ("第N行" or "Row N") and lists the row's first two filled values after the colon.
const ROW_HEAD = /^##\s+(?:(.*?) · )?(第(\d+)行|Row (\d+)):(.*)$/;
const rowHead = chunk => chunk.element_kind === 'text' && String(chunk.text).trim().split('\n').at(-1).match(ROW_HEAD);
// An XFA form field passage (xfa.py): `xfa: data/STR[1]/Header[1]/FormType[1] = "STR"`, the value a JSON string. The label is
// the parent and the field, "[n]" kept only when n is above 1; the full path stays as the title. Not well formed: read as any pair.
const XFA = /^xfa: (data(?:\/[^/\s=]+)+) = ("(?:[^"\\]|\\.)*")$/;
const xfaPair = chunk => {
  const m = chunk.element_kind === 'field' && XFA.exec(String(chunk.text).trim());
  if (!m) return null;
  let value;
  try { value = JSON.parse(m[2]); } catch { return null; }
  const names = m[1].split('/').slice(1).map(part => part.replace(/\[1\]$/, ''));
  return {label: names.slice(-2).join(' › '), value, title: m[1]};
};
const pair = chunk => {
  const x = xfaPair(chunk);
  if (x) return x;
  const at = String(chunk.text).indexOf(': ');
  return chunk.element_kind === 'field' && at > 0 ? {label: chunk.text.slice(0, at).trim(), value: chunk.text.slice(at + 2).trim()} : null;
};

// Where a table ends is read from the data. A row that another row heading of the same table follows owns its whole
// run of fields; their labels are the table's columns. The last row owns the fields whose label is a column or whose
// value its heading lists (a column first seen in the last row); with no columns yet, the fields up to a repeated
// label. What is left is one footer field (a total) or, when two or more, a form list of its own. A row number that
// does not grow starts a new table.
// A source cut with the cell mark (chunk_strategy "table_cell", chunk_index.py) needs no guessing: a row's cells are
// exactly its marked fields, and the first unmarked field ends the table. Sources cut earlier keep the rule above.
export function groupPassages(items) {
  const marked = items.some(x => x.chunk.chunk_strategy === 'table_cell');
  const cell = x => pair(x.chunk) && (!marked || x.chunk.chunk_strategy === 'table_cell');
  const out = [];
  let i = 0;
  while (i < items.length) {
    const head = rowHead(items[i].chunk);
    if (head) {
      const table = {kind: 'table', key: 't:' + items[i].chunk.chunk_id, section: head[1] || '', rows: [], footer: []};
      let last = 0;
      for (let h = head; h && (h[1] || '') === table.section; h = i < items.length && rowHead(items[i].chunk)) {
        const number = Number(h[3] || h[4]);
        if (table.rows.length && number <= last) break;
        // A heading merged into prose stays a prose card: the prose and its links are evidence of their own.
        const pure = !String(items[i].chunk.text).trim().includes('\n');
        if (!pure && table.rows.length) break;
        if (!pure) out.push({kind: 'prose', item: items[i]});
        last = number;
        const row = {label: h[2], head: pure ? items[i] : null, listed: h[5].split(' | ').map(v => v.trim()), cells: []};
        for (i++; i < items.length && cell(items[i]); i++) row.cells.push({...pair(items[i].chunk), item: items[i]});
        table.rows.push(row);
      }
      if (marked) {   // after the cells: one field is the table's footer, two or more are a form
        let k = i;
        while (k < items.length && pair(items[k].chunk)) k++;
        if (k - i === 1) table.footer = [{...pair(items[i].chunk), item: items[i++]}];
      }
      const end = table.rows.at(-1), columns = new Set(table.rows.slice(0, -1).flatMap(r => r.cells.map(c => c.label)));
      let n = 0;
      if (marked) n = end.cells.length;
      else if (columns.size) while (n < end.cells.length && (columns.has(end.cells[n].label) || end.listed.includes(end.cells[n].value))) n++;
      else while (n < end.cells.length && !end.cells.slice(0, n).some(c => c.label === end.cells[n].label)) n++;
      const rest = end.cells.splice(n);
      if (rest.length === 1) table.footer = rest;
      else i -= rest.length;   // two or more trailing fields are a form of their own
      // first seen, so a dropped cell keeps alignment; a label a row repeats is as many columns as its most repeats
      table.columns = [];
      table.rows.forEach(r => r.cells.forEach((c, n) => {
        const repeat = r.cells.slice(0, n + 1).filter(x => x.label === c.label).length;
        if (table.columns.filter(name => name === c.label).length < repeat) table.columns.push(c.label);
      }));
      out.push(table);
    } else if (pair(items[i].chunk)) {
      const form = {kind: 'form', key: 'f:' + items[i].chunk.chunk_id, cells: []};
      for (; i < items.length && pair(items[i].chunk); i++) form.cells.push({...pair(items[i].chunk), item: items[i]});
      out.push(form);
    } else out.push({kind: 'prose', item: items[i++]});
  }
  return out;
}

// The cell a table shows in row `row` under column `j`. A label may repeat in a row (two "2025" columns): the n-th
// column of that name shows the row's n-th cell of that name, so no cell is hidden behind the first.
export function cellAt(row, columns, j) {
  return row.cells.filter(c => c.label === columns[j])[columns.slice(0, j).filter(name => name === columns[j]).length];
}
