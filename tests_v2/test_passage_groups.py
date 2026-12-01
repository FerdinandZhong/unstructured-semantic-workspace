"""OF-45: the display-only grouping of Evidence passages into tables and form lists (app/src/group.mjs), run with node.

Each case is a list of passages ("H:" a text passage, "F:" a field passage, "C:" a field passage the cutter marked as a
table cell (chunk_strategy "table_cell"), plain text a prose passage) and the shape
the reader should see: ("table", section, [(row label, [cell labels])], [footer labels]), ("form", [labels]) or
("prose", text)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

GROUP = Path(__file__).resolve().parents[1] / "docs/design/v2-workspace/app/src/group.mjs"
NODE = shutil.which("node")

SCRIPT = """
import {groupPassages, cellAt} from %s;
const cases = JSON.parse(process.argv[1]);
const ids = g => g.kind === 'prose' ? [g.item] : g.kind === 'form' ? g.cells.map(c => c.item)
  : [...g.rows.flatMap(r => [...(r.head ? [r.head] : []), ...r.cells.map(c => c.item)]), ...g.footer.map(c => c.item)];
const shape = g => g.kind === 'prose' ? ['prose', g.item.chunk.text]
  : g.kind === 'form' ? ['form', g.cells.map(c => c.label)]
  : ['table', g.section, g.rows.map(r => [r.label, r.cells.map(c => c.label)]), g.footer.map(c => c.label)];
console.log(JSON.stringify(cases.map(items => {
  const groups = groupPassages(items.map((text, n) => {
    const kind = /^[FC]:/.test(text) ? 'field' : 'text';
    const strategy = text.startsWith('C:') ? 'table_cell' : kind === 'field' ? 'whole_field' : 'markdown';
    return {chunk: {chunk_id: 'c' + n, element_kind: kind, chunk_strategy: strategy, text: text.replace(/^[FCH]:/, '')}, links: []};
  }));
  // what Evidence.jsx shows: each table row's head and the cell under each column, each footer cell, each form cell
  const shown = g => g.kind !== 'table' ? ids(g) : [...g.rows.flatMap(r => [...(r.head ? [r.head] : []),
    ...g.columns.map((_, j) => cellAt(r, g.columns, j)?.item).filter(Boolean)]), ...g.footer.map(c => c.item)];
  return {shape: groups.map(shape), ids: groups.flatMap(ids).map(item => item.chunk.chunk_id),
          shown: groups.flatMap(shown).map(item => item.chunk.chunk_id)};
})));
""" % json.dumps(GROUP.as_uri())

CASES = {
    # The five inputs of review 1 (27 November 2026)
    "form fields after a table stay a form": (
        ["H:## T · 第1行: 1", "F:a: 1", "F:b: 2", "H:## T · 第2行: 3", "F:a: 3", "F:b: 4", "F:签订日期: 2024", "F:买受人: X"],
        [["table", "T", [["第1行", ["a", "b"]], ["第2行", ["a", "b"]]], []], ["form", ["签订日期", "买受人"]]]),
    "a column first seen in the last row is a column": (
        ["H:## T · 第1行: 1", "F:a: 1", "H:## T · 第2行: 2 | 9", "F:a: 2", "F:c: 9", "H:## next"],
        [["table", "T", [["第1行", ["a"]], ["第2行", ["a", "c"]]], []], ["prose", "## next"]]),
    "heading-only rows keep the last row's fields": (
        ["H:## T · 第1行: x", "H:## T · 第2行: 3", "F:a: 3", "H:## next"],
        [["table", "T", [["第1行", []], ["第2行", ["a"]]], []], ["prose", "## next"]]),
    "a restarted row number starts a new table": (
        ["H:## T · 第1行: 1", "F:a: 1", "H:## T · 第2行: 2", "F:a: 2", "H:## T · 第1行: 5", "F:a: 5"],
        [["table", "T", [["第1行", ["a"]], ["第2行", ["a"]]], []], ["table", "T", [["第1行", ["a"]]], []]]),
    # Review fix 2: the cutter marks table cells (chunk_strategy "table_cell"); a source with marks is read by them
    "marked: a one-row table ends at the first unmarked field": (
        ["H:## S · 第1行: 1 | 2", "C:a: 1", "C:b: 2", "F:买受人: X", "F:卖方: Y"],
        [["table", "S", [["第1行", ["a", "b"]]], []], ["form", ["买受人", "卖方"]]]),
    "marked: a column first seen in the last row beyond the heading's values": (
        ["H:## T · 第1行: 1 | 2", "C:a: 1", "C:b: 2", "H:## T · 第2行: 3 | 4", "C:a: 3", "C:b: 4", "C:d: 5", "F:总计: 9"],
        [["table", "T", [["第1行", ["a", "b"]], ["第2行", ["a", "b", "d"]]], ["总计"]]]),
    "unmarked: the one-row input as before (the cutter's mark is what tells)": (
        ["H:## S · 第1行: 1 | 2", "F:a: 1", "F:b: 2", "F:买受人: X", "F:卖方: Y"],
        [["table", "S", [["第1行", ["a", "b", "买受人", "卖方"]]], []]]),
    "unmarked: a column beyond the heading's values as before": (
        ["H:## T · 第1行: 1 | 2", "F:a: 1", "F:b: 2", "H:## T · 第2行: 3 | 4", "F:a: 3", "F:b: 4", "F:d: 5", "H:## next"],
        [["table", "T", [["第1行", ["a", "b"]], ["第2行", ["a", "b"]]], ["d"]], ["prose", "## next"]]),
    # Item 5 is the rendering (a row label without a link is still a selectable cell): the browser test checks it.
    # Cases the reviewer found right, kept
    "one total after the table is its footer": (
        ["H:## T · 第1行: 1", "F:a: 1", "F:b: 2", "H:## T · 第2行: 3", "F:a: 3", "F:b: 4", "F:总计: 7", "H:## next"],
        [["table", "T", [["第1行", ["a", "b"]], ["第2行", ["a", "b"]]], ["总计"]], ["prose", "## next"]]),
    "a dropped blank cell keeps its row": (
        ["H:## T · 第1行: 1", "F:a: 1", "F:b: 2", "F:c: 3", "H:## T · 第2行: 4", "F:a: 4", "F:c: 6", "H:## next"],
        [["table", "T", [["第1行", ["a", "b", "c"]], ["第2行", ["a", "c"]]], []], ["prose", "## next"]]),
    "a value holding ': ' splits at the first": (
        ["F:a: b: c", "F:d: e"], [["form", ["a", "d"]]]),
    "a prose passage starting with ## is prose": (
        ["H:## 1. Parties\nThe buyer.", "F:a: 1"], [["prose", "## 1. Parties\nThe buyer."], ["form", ["a"]]]),
    "two section names are two tables": (
        ["H:## T · 第1行: 1", "F:a: 1", "H:## U · 第1行: 2", "F:a: 2"],
        [["table", "T", [["第1行", ["a"]]], []], ["table", "U", [["第1行", ["a"]]], []]]),
    # Public Federal Reserve G.19 (27 November 2026): a header names a year once per quarter, so a row has two "2025"
    # cells; the page showed only the first of them and hid 45 of 402 passages
    "a label repeated in a row is two columns": (
        ["H:## Credit · Row 1: 5.7 | 7.7", "C:2024: 5.7", "C:2025: 7.7", "C:2025: 8.1", "C:2026: 2.6",
         "H:## Credit · Row 2: 6.9 | 15.4", "C:2024: 6.9", "C:2025: 15.4", "C:2025: 9.0", "C:2026: 3.3"],
        [["table", "Credit", [["Row 1", ["2024", "2025", "2025", "2026"]], ["Row 2", ["2024", "2025", "2025", "2026"]]], []]]),
    "Latin Row N": (
        ["H:## Lines · Row 1: x", "F:Item: x", "F:Qty: 2", "H:## Lines · Row 2: y", "F:Item: y", "F:Qty: 3"],
        [["table", "Lines", [["Row 1", ["Item", "Qty"]], ["Row 2", ["Item", "Qty"]]], []]]),
    "a heading merged into prose stays a prose card before the table": (
        ["H:Intro.\n\n## T · 第1行: 1", "F:a: 1", "H:## T · 第2行: 2", "F:a: 2"],
        [["prose", "Intro.\n\n## T · 第1行: 1"], ["table", "T", [["第1行", ["a"]], ["第2行", ["a"]]], []]]),
}


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("name", list(CASES))
def test_passage_groups(name):
    items, expected = CASES[name]
    out = subprocess.run([NODE, "--input-type=module", "-e", SCRIPT, json.dumps([items])],
                         capture_output=True, text=True, check=True).stdout
    got = json.loads(out)[0]
    assert got["shape"] == expected
    assert sorted(got["ids"]) == sorted(f"c{n}" for n in range(len(items)))   # every passage shows exactly once
    assert sorted(got["shown"]) == sorted(got["ids"])                            # and the page renders each of them


XFA_SCRIPT = """
import {groupPassages} from %s;
const texts = JSON.parse(process.argv[1]);
const groups = groupPassages(texts.map((text, n) => ({chunk: {chunk_id: 'c' + n, element_kind: 'field', chunk_strategy: 'whole_field', text}, links: []})));
console.log(JSON.stringify(groups.map(g => g.cells.map(c => [c.label, c.value, c.title || null]))));
""" % json.dumps(GROUP.as_uri())


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_xfa_field_passages_read_as_label_and_value():
    texts = ['xfa: data/STR[1]/Header[1]/FormType[1] = "STR"', 'xfa: data/STR[1]/Account[2]/Number[1] = "A-9"',
             'xfa: data/STR[1]/Header[1]/Note[1] = "say \\"hi\\" \\u00e9"', 'xfa: data/STR[1]/Total[1] = "7"',
             'xfa: data/STR[1]/Header[1]/Odd[1] = bad json', "名称: Alpha"]
    out = subprocess.run([NODE, "--input-type=module", "-e", XFA_SCRIPT, json.dumps(texts)],
                         capture_output=True, text=True, check=True).stdout
    [cells] = json.loads(out)
    assert cells[:4] == [
        ["Header › FormType", "STR", "data/STR[1]/Header[1]/FormType[1]"],
        ["Account[2] › Number", "A-9", "data/STR[1]/Account[2]/Number[1]"],
        ["Header › Note", 'say "hi" \u00e9', "data/STR[1]/Header[1]/Note[1]"],
        ["STR › Total", "7", "data/STR[1]/Total[1]"]]
    assert cells[4][0] == "xfa"          # not a well-formed XFA value: read as before
    assert cells[5] == ["名称", "Alpha", None]     # non-XFA pairs are read as before
