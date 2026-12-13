"""Chunk index: the metadata of unstructured data.

One LanceDB row per chunk with text, position, labels, scope, vector and (later) a catalog entry.
V1 splitters run unchanged through `multimedia_rag.chunking`; this module only shapes their input
and output. Single writer, like `core.Evidence`.

Why a separate table, not `core.Evidence`: that table needs a non-null vector, a fixed column set
and chunk text that is a byte substring of the raw artifact. A chunk row needs a nullable vector
(embedding can fail), source revision, labels, time and speaker fields. `EmbeddingSpace` and its
manifest check are reused so one index never mixes vector spaces.
"""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from importlib import metadata
import contextvars
import json
import math
import os
import re
import sys
import time
from pathlib import Path

from multimedia_rag.chunking import ChunkConfig, assemble, chunks_for

from .core import EmbeddingSpace, atomic_json
from . import providers
from . import telemetry
from . import xfa
from . import zh_text

# ponytail: IVF_FLAT needs no codebook training and trained fine on 10 rows in lancedb 0.41.0, but an
# index only pays off on larger tables. Below this row count search is exact (brute force).
VECTOR_INDEX_MIN_ROWS = 256
BATCH = 16
EMBED_MODEL, EMBED_DIMENSION = providers.embed_model(), providers.embed_dimension()
TABLE = "chunks"
# A copy of `text` under a second full-text index that segments Chinese (ICU word segmentation). `text` keeps the
# English index (stemming), which ICU lowers; a query with CJK characters uses this column. Measured on 26 November
# 2026: scratchpad index1, plan 2026-11-26-v2-indexing.
CJK_TEXT = "text_cjk"
# Concept search L2 (c), plan 2026-11-26-v2-5-concept-search: the names (both languages) of the approved concepts and
# definitions a passage is labelled with, under its own full-text index. Filled by `set_labels`; never returned.
LABEL_TEXT = "label_text"
# Stage 2B (plan 2026-12-08): a row is an evidence unit. Null on every row written before; a null modality reads as text.
EVIDENCE = ("modality", "region", "media_id")
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")


# ---------------------------------------------------------------- units and chunking

def _split_tables(markdown):
    """Yield (is_table, text) blocks; a table is a run of pipe-delimited lines."""
    block, table = [], False
    for line in markdown.split("\n"):
        is_row = bool(_TABLE_LINE.match(line))
        if is_row != table and block:
            yield table, "\n".join(block)
            block = []
        table = is_row
        block.append(line)
    if block:
        yield table, "\n".join(block)


def field_passages_enabled():
    """On by default; `V2_FIELD_PASSAGES=0` turns `_field_units` off."""
    return os.environ.get("V2_FIELD_PASSAGES", "").strip() != "0"


def form_fields_enabled():
    """V2_FORM_FIELDS (round 3b), off by default: the label-and-value cut of `_zh_units` applies to a form in any
    language, not only to a Chinese one."""
    return os.environ.get("V2_FORM_FIELDS", "").strip().lower() in ("1", "on", "true", "yes")


def link_fixes():
    """V2_LINK_FIXES (task P1, 3 December 2026), off by default: the first batch of cutting fixes. Each one extends a
    cut that has its own switch (V2_FORM_FIELDS, V2_ZH_LINKING, V2_AMENDMENTS) and acts only where that cut is on."""
    return os.environ.get("V2_LINK_FIXES", "").strip().lower() in ("1", "on", "true", "yes")


def units_from_pages(pages, *, fields=None):
    """OCR pages, local text and XFA field listings: pages of markdown.

    With `fields` (default `V2_FIELD_PASSAGES`) a detached OCR table is read in place of its `[tbl-N.md](tbl-N.md)`
    reference, and a label-and-value layout becomes one `field` unit per pair (see `_field_units`)."""
    fields = field_passages_enabled() if fields is None else fields
    zh, section, forms = zh_text.enabled("rows"), "", form_fields_enabled()
    amendments = os.environ.get("V2_AMENDMENTS", "").strip().lower() in ("1", "on", "true", "yes")
    fixes, title = link_fixes(), None   # V2_LINK_FIXES; the first line of the document is its title
    units = []
    for page in pages:
        markdown = _inline_tables(page) if fields else page.get("markdown") or ""
        lines = [x for x in markdown.split("\n") if x.strip()]
        if xfa.passages_enabled() and lines and all(re.match(r"xfa:(data|choice)/", x) for x in lines):
            units += [{**u, "page": page["index"]} for u in xfa.passage_units(lines, page.get("xfa_choices"))]   # V2_XFA_PASSAGES (task A2)
            continue
        markdown = "\n".join(x for x in markdown.split("\n") if not x.startswith("xfa:choice/"))   # never passage text (M6)
        if fixes and (zh or forms):
            markdown = _fix_lines(markdown, forms)
        least = MIN_PAIRS   # V2_FORM_FIELDS: on a page of a form, a short block of fields under its line table is cut too
        if forms and sum(bool(_pair(x) or _ZH_PAIR.match(x.strip())) for x in markdown.split("\n")) >= MIN_PAIRS:
            least = 1
        for is_table, text in _split_tables(markdown):
            if text.strip():
                title = text.strip().split("\n")[0] if title is None else title
                marked = fixes and bool(_CHANGE_MARK.search(f"{title}\n{section}"))   # 2f: a change, by its wording
                found = _change_rows(text, marked) if amendments and is_table else None
                found = found or (_zh_units(text, is_table, section, forms, amendments, least, fixes) if zh or forms else None)
                found = found or (_zh_clauses(text) if zh and not is_table else None)
                found = found or (_numbered_clauses(text) if amendments and not is_table else None)
                found = found or (_list_units(text) if fixes and amendments and not is_table else None)
                if not is_table:   # the last heading seen names the section of a table that follows
                    section = ([m[1] for m in re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", text)] or [section])[-1]
                found = found or (_field_units(text, is_table) if fields else None)
                units += [{**u, "page": page["index"]} for u in found] if found else [
                    {"text": text, "page": page["index"], "element": "table" if is_table else "text"}]
    return units


# ---------------------------------------------------------------- label-and-value layouts (V2_FIELD_PASSAGES)

_LABEL = r"[A-Za-z][A-Za-z0-9 /&()'.,-]{0,59}"
_GAP_PAIR = re.compile(rf"^ {{0,3}}({_LABEL}?) {{3,}}(\S.{{0,300}}?)\s*$")   # pypdf layout: label, 3+ spaces, value
_BOLD = re.compile(r"^\*\*(.+?)\*\*$")
MIN_PAIRS = 3


def _label_like(text):
    return 0 < len(text.split()) <= 6 and not re.search(r"[.:;!?]$", text) and re.search(r"[A-Za-z]", text)


def _inline_tables(page):
    """The page markdown with each `[id](id)` reference to a detached markdown table replaced by the table."""
    from .ocr_tables import _REFERENCE, _reference_id
    tables = {_reference_id(t["id"]): t["content"] for t in page.get("tables") or ()
              if isinstance(t, dict) and isinstance(t.get("id"), str) and isinstance(t.get("content"), str)
              and not t["content"].lstrip().lower().startswith("<table")}   # ponytail: HTML tables stay references
    markdown = page.get("markdown") or ""
    return _REFERENCE.sub(lambda m: "\n" + tables[_reference_id(m[1])].strip() + "\n"
                          if _reference_id(m[1]) in tables else m[0], markdown)


def _field_units(text, is_table):
    """`field` units ("Label: value") for a label-and-value layout, else None (the block stays as it is).

    A table qualifies when it has two columns and every label cell is bold: a printed label column. A text block
    qualifies when at least MIN_PAIRS lines are a short label, three or more spaces, and a value that starts in one
    shared column (the layout text of a printed form); only lines with that value column are pairs. In such a block a
    short line between blank lines becomes a `## heading` text unit, so the passage context names its section; other
    lines stay text. Decided from layout only, never from a name or a title."""
    from .ocr_tables import _SEPARATOR, _pipe_cells
    if is_table:
        rows = [_pipe_cells(line) for line in text.split("\n") if line.strip()]
        rows = [r for r in rows if r and not all(_SEPARATOR.match(c) for c in r)]
        pairs = [(_BOLD.match(r[0]), r[1]) for r in rows if len(r) == 2]
        if len(rows) < 2 or len(pairs) != len(rows) or not all(b and _label_like(b[1]) and v for b, v in pairs):
            return None
        return [{"text": f"{b[1].strip()}: {v}", "element": "field"} for b, v in pairs]
    lines = text.split("\n")
    matches = [m if m and _label_like(m[1]) else None for m in map(_GAP_PAIR.match, lines)]
    columns = Counter(m.start(2) for m in matches if m)
    column, count = columns.most_common(1)[0] if columns else (None, 0)
    if count < MIN_PAIRS:
        return None
    matches = [m if m and m.start(2) == column else None for m in matches]
    units, prose = [], []

    def flush():
        if "\n".join(prose).strip():
            units.extend(_zh_clauses("\n".join(prose)) or [{"text": "\n".join(prose).strip(), "element": "text"}])
        prose.clear()
    for n, (line, match) in enumerate(zip(lines, matches)):
        alone = not lines[n - 1].strip() if n else True
        alone = alone and (n + 1 == len(lines) or not lines[n + 1].strip())
        if match:
            flush()
            units.append({"text": f"{match[1].strip()}: {match[2].strip()}", "element": "field"})
        elif alone and _label_like(line.strip()) and not re.search(r"\d", line):   # a heading line between blanks
            flush()
            prose.append("## " + line.strip())
        else:
            prose.append(line.strip())
    flush()
    return units


# ---------------------------------------------------------------- Chinese layouts (V2_ZH_LINKING)

_ZH_PAIR = re.compile(r"^[☑☐■□√\s]*([㐀-鿿][㐀-鿿A-Za-z0-9（）()、/ ]{0,14})[：:]\s*(\S.{0,200})$")
_BLANK = re.compile(r"^[\sxX×／/\-—_。.无]*$")   # an unfilled cell or blank of a form
# V2_FORM_FIELDS: a Latin label, then a colon or a gap of two or more spaces, then the value (OCR of a printed form)
_PAIR = re.compile(rf"^(?:[-*]\s+)?({_LABEL}?)(?:\s*:| {{2,}})\s*(\S.{{0,200}})$")


def _pair(line):
    """A Latin "label: value" or "label  value" line of a form, else None. The label has one to six words; after a
    gap without a colon the label and the value are one span each and the value ends no sentence."""
    m = _PAIR.match(re.sub(r"\*\*|__", "", line).strip())
    if not m or not 0 < len(m[1].split()) <= 6 or re.search(r"[;!?]", m[1]) or _BLANK.match(m[2]):
        return None
    gap = not m[0][m.end(1):m.start(2)].strip()
    if gap and (not _label_like(m[1]) or "  " in m[2] or re.search(r"[.;:!?]$", m[2])):
        return None
    return m


_BOLD = re.compile(r"\*\*(.+?)\*\*")
_NUMBER = re.compile(r"[$€£¥￥]?\s*[-+]?[\d.,]*\d[\d.,]*\s*(?:%|[A-Za-z]{1,3}|[万亿千百元]{1,2})?")   # a quantity: 12, $4.50, 1.2m, 120万
_YEAR = re.compile(r"(?:19|20)\d\d")


def _plain_pairs(rows):
    """True when table rows read label, value, label, value without bold labels:
    - shape: 2 to 6 rows of one even width of 4 or more;
    - labels: in every pair that is not wholly empty the label cell (even position) is filled, has no digit, has at
      most six words and differs from every other label of the block;
    - values in row 1: a real table's first row is its headings, so row 1 must hold a value: an odd cell with a digit,
      no space, and more than a lone year ("81", "SO45312", "2024年9月29日"; not "Q1 2025", "2024年金额", "Value 2024");
      and no two odd cells of row 1 with a letter share one shape once digits are masked ("Q1", "Q2");
    - columns: no value column is all quantities (12, $4.50, 1.2m, 120万) under a row-1 cell that is not one.
    ponytail: shape cues, so the safe side wins: a pair block with no such value in row 1 (only "Jane Doe", a lone
    "2024", "Line 2 address" as a label), more than 6 rows, or one value column of only quantities below row 1 stays
    a table. A real table of 2 to 6 rows with distinct short digit-free text in its even columns, a one-token heading
    with a digit that is no lone year and unlike the other headings ("Test1 | Final") over mixed values is misread
    as pairs; so is a headless two-up list ("Widget | $4.50 | Gadget | $7.00")."""
    width = len(rows[0]) if rows else 0
    if not 2 <= len(rows) <= 6 or width < 4 or width % 2 or any(len(r) != width for r in rows):
        return False
    labels = [r[i].strip() for r in rows for i in range(0, width, 2) if r[i].strip() or r[i + 1].strip()]
    if len(set(labels)) != len(labels) or not all(x and not re.search(r"\d", x) and len(x.split()) <= 6 for x in labels):
        return False
    first = [rows[0][i].strip() for i in range(1, width, 2)]
    if not any(re.search(r"\d", c) and not re.search(r"\s", c) and not _YEAR.fullmatch("".join(re.findall(r"\d+", c)))
               for c in first):
        return False
    shapes = [re.sub(r"\d+", "#", c) for c in first if re.search(r"\d", c) and re.search(r"[^\W\d_]", c)]
    if len(set(shapes)) != len(shapes):
        return False
    return not any((body := [r[i].strip() for r in rows[1:] if r[i].strip()])
                   and all(_NUMBER.fullmatch(c) for c in body) and not _NUMBER.fullmatch(rows[0][i].strip())
                   for i in range(1, width, 2))


def _is_pair(line, forms):
    """The form cut of `_zh_units` reads this line as a label and its value."""
    m = _ZH_PAIR.match(line.strip())
    return bool(m and not re.search(r"[。，；,;]", m[1]) and not _BLANK.match(m[2])) or bool(forms and _pair(line))


_BOLD_LABEL = re.compile(r"\*\*([^*\n]{1,60}?)\s*[:：]\s*\*\*\s*|\*\*([^*\n]{1,60}?)\*\*\s*[:：]\s*")
# a label of words without a digit, then the value from the first word with a digit; no colon anywhere
_SPACED = re.compile(r"^([^\s\d:：|#*>-][^\d:：|]{0,39}?)\s+(\S*\d[^:：|]{0,59})$")
_STOP = {"on", "in", "of", "the", "was", "by", "to", "and", "at", "for", "is", "are", "were", "has", "have", "be", "a", "an"}
# a value: one code with a digit, or a number, date or amount (currency first, a unit or currency code of up to four letters after)
_VALUE_ONLY = re.compile(r"(?=\S*\d)[A-Za-z0-9]+(?:[-_/.][A-Za-z0-9]+)*|(?:[A-Z]{3}\s?|[$€£¥￥]\s?)?\d[\d,.\-/:年月日 ]*(?:\s?[A-Za-z%㐀-鿿]{1,4})?")


def _label_line(m):
    """1a: the label starts upper-case (or is Chinese), holds no stop word; the value is only a number, date, amount or code."""
    label = m[1].strip()
    return (label[0].isupper() or "㐀" <= label[0] <= "鿿") and not _STOP & set(label.lower().split()) \
        and bool(_VALUE_ONLY.fullmatch(m[2].strip()))


def _counts(cells):
    """V2_LINK_FIXES (2a): small integers that start at 1 and strictly increase."""
    # ponytail: a first column of rising quantities from 1 (price breaks 1, 10, 50) also reads as a counter
    # and is dropped, as with the switch off; cap the step between values if such tables appear.
    nums = [int(c.strip()) if re.fullmatch(r"\d{1,3}", c.strip()) else 0 for c in cells]
    return nums[:1] == [1] and all(a < b for a, b in zip(nums, nums[1:]))


def _fix_lines(markdown, forms):
    """V2_LINK_FIXES, the lines of a page before the form cut; a table line is never touched.
    2d: a line that starts with a bold label and holds a second one becomes one "Label: value" line per bold label.
    1a: `MIN_PAIRS` or more lines in a row (blank lines apart) that read label, space, value with no colon, each with
    another label, become "Label: value" lines. A line is rewritten only when the form cut then reads it as a pair.
    ponytail: without a colon only a value that starts at the first word with a digit is told from its label
    ("Order date 2024-07-30"); "Vendor Northwind Cycles" stays as it is, and "Ship method CARGO 5" gets the label
    "Ship method CARGO". A model call that splits label and value would lift this limit."""
    lines = []
    for line in markdown.split("\n"):
        marks = [] if _TABLE_LINE.match(line) else list(_BOLD_LABEL.finditer(line))
        parts = [f"{(m[1] or m[2]).strip()}: {line[m.end():(n.start() if n else len(line))].strip()}"
                 for m, n in zip(marks, [*marks[1:], None])]
        split = len(marks) > 1 and not line[:marks[0].start()].strip() and all(_is_pair(x, forms) for x in parts)
        lines += parts if split else [line]
    run = []   # indices of the label and value lines of the run that is open

    def close():
        found = [_SPACED.match(lines[i].strip()) for i in run]
        if len(run) >= MIN_PAIRS and len({m[1].strip().lower() for m in found}) == len(run):
            for i, m in zip(run, found):
                new = f"{m[1].strip()}: {m[2].strip()}"
                lines[i] = new if _is_pair(new, forms) and not _is_pair(lines[i], forms) else lines[i]
        run.clear()
    for i, line in enumerate(lines):
        m = None if _TABLE_LINE.match(line) or _LIST_ITEM.match(line) else _SPACED.match(line.strip())
        if m and len(m[1].split()) <= 6 and not re.search(r"[.;!?。；！？]$", m[2].strip()) and _label_line(m):
            run.append(i)
        elif line.strip():
            close()
    close()
    return "\n".join(lines)


_CELL = re.compile(r"^(?:\*\*([^*]{1,60}?)\s*[:：]?\s*\*\*\s*[:：]?|([^:：\d*]{1,40})[:：])\s*(\S.*)$")


def _label_cells(rows):
    """V2_LINK_FIXES (2d, 2e): one `field` unit per filled cell when every filled cell of the table holds a label
    marked off from its value (a bold label, or a label without a digit and a colon); else None. A cell above an
    empty cell is kept: no cell is the label of the cell under it."""
    cells = [c.strip() for r in rows for c in r if not _BLANK.match(c)]
    found = [_CELL.match(c) for c in cells]
    if len(cells) < 2 or not all(found):
        return None
    return [{"text": f"{(m[1] or m[2]).strip()}: {m[3].strip()}", "element": "field"} for m in found]


def _header_rows(head, data):
    """V2_LINK_FIXES (2b, 2c): {index in `data`: its cells} for each row that is a new header row of the rows after it
    (a stacked header, the labels of a totals row). Its filled cells are all short and without a digit, they are not
    the header before, the next row holds a digit and fills no column this row leaves empty, and one of its cells
    stands in a column where a row above it, under the header before, holds a digit; a cell under each of its filled
    cells holds a digit, and the next row holds numbers and dates only (a word such as "pending" in a number column).
    ponytail: shape cues. A data row of words only ("Cap | Blue | to be agreed") above a row with a number, in a
    column that held numbers, is read as a header row."""
    out, numeric, head = {}, set(), [" ".join(c.split()) for c in head]
    for at, row in enumerate(data):
        cells = [" ".join(c.split()) for c in row]
        filled = {i for i, c in enumerate(cells) if not _BLANK.match(c)}
        after = data[at + 1] if at + 1 < len(data) else []
        if filled and cells != head and numeric & filled and any(re.search(r"\d", c) for c in after) \
                and all(i < len(after) and re.search(r"\d", after[i]) for i in filled) \
                and all(_cell_kind(c) != "text" for c in after if not _BLANK.match(c)) \
                and all(len(cells[i]) <= 30 and len(cells[i].split()) <= 6 and not re.search(r"\d", cells[i]) for i in filled) \
                and all(i in filled for i, c in enumerate(after) if not _BLANK.match(c)):
            out[at], head, numeric = cells, cells, set()
        else:
            numeric |= {i for i, c in enumerate(cells) if re.search(r"\d", c)}
    return out


def _zh_units(text, is_table, section="", forms=False, numbered=False, least=MIN_PAIRS, fixes=False):
    """For a Chinese block, else None. A table with a Chinese header row becomes, per data row, a `## 第N行: ...`
    heading (its first two filled cells) and one `field` unit per filled cell, "header: cell": one stated value per
    passage, so a row of six values is not cut to the three links of one passage. A text block with at least
    MIN_PAIRS `label：value` lines (a short Chinese label) gives one `field` unit per such line; other lines stay text.
    With `forms` (V2_FORM_FIELDS) the same cut applies in any language: a header row of any script (`## Row N: ...`),
    and Latin `label: value` or `label  value` lines (`_pair`); with `numbered` (V2_AMENDMENTS) the other lines are
    still cut at numbered clauses, as a block without fields is; `least` pairs make a block a form."""
    from .ocr_tables import _SEPARATOR, _pipe_cells
    if is_table:
        rows = [_pipe_cells(line) for line in text.split("\n") if line.strip()]
        rows = [r for r in rows if r and not all(_SEPARATOR.match(c) for c in r)]
        cjk = zh_text.has_cjk(" ".join(rows[0])) if rows else False
        bold = [[_BOLD.fullmatch(c.strip()) for c in r] for r in rows]
        if fixes and (forms or cjk) and (cells := _label_cells(rows)):
            return cells
        if forms and rows and all(len(r) >= 2 and len(r) % 2 == 0 and all(b[0::2]) and not any(b[1::2])
                                  for r, b in zip(rows, bold)):
            # round 3e: a header printed as label, value, label, value with bold labels gives one field per pair
            # the cue is the bold label of the OCR text; a header without bold labels is round 3h below
            return [{"text": f"{b[i][1].strip()}: {r[i + 1].strip()}", "element": "field"}
                    for r, b in zip(rows, bold) for i in range(0, len(r), 2) if not _BLANK.match(r[i + 1])] or None
        if forms and _plain_pairs(rows):
            # round 3h: the same header without bold labels, recognised by shape (see `_plain_pairs`)
            return [{"text": f"{r[i].strip().rstrip(':：').strip()}: {r[i + 1].strip()}", "element": "field"}
                    for r in rows for i in range(0, len(r), 2) if not _BLANK.match(r[i + 1])] or None
        if forms and len(rows) >= 2 and all(len(r) == 2 for r in rows) and not any(re.search(r"\d", r[0]) for r in rows):
            # round 3c: a header rendered as a two-column table of labels and values gives one field per row; a first
            # row without a digit is the table's own header ("Field | Value"): a heading, never asked
            head = [] if re.search(r"\d", rows[0][1]) else [{"text": f"## {rows[0][0].strip()} | {rows[0][1].strip()}",
                                                               "element": "text"}]
            return head + [{"text": f"{a.strip()}: {b.strip()}", "element": "field"}
                           for a, b in rows[len(head):] if a.strip() and not _BLANK.match(b)] or None
        if len(rows) < 2 or len(rows[0]) < 3 or not (cjk or forms):
            return None
        head = [" ".join(c.split()) for c in rows[0]]
        data = [r for r in rows[1:] if len(r) == len(head)]
        if not data:
            return None
        counter = [n for n in range(len(head)) if all(re.fullmatch(r"\d{1,3}", r[n].strip()) for r in data)][:1]
        heads = _header_rows(head, data) if fixes else {}
        if fixes:   # 2a: a counter is the first column, small integers from 1 that increase (1, 2, 6) down to the next header row
            first = data[:min(heads, default=len(data))]
            counter = [0] if len(first) > 1 and _counts(r[0] for r in first) else []
        units, n = [], 0
        for at, row in enumerate(data):
            if at in heads:
                head, counter = heads[at], []
                continue
            n += 1
            cells = [(head[i], row[i].strip()) for i in range(len(head))
                     if i not in counter and head[i] and not _BLANK.match(row[i])]
            if not cells:
                continue
            where = f"{section} · " if section else ""
            row = f"第{n}行" if cjk else f"Row {n}"
            units.append({"text": f"## {where}{row}: " + " | ".join(v for _, v in cells[:2]), "element": "text"})
            units += [{"text": f"{h}: {v}", "element": "field", "cell": True} for h, v in cells]   # marked: a cell of a table row
        return units or None
    if not (forms or zh_text.has_cjk(text)):
        return None
    matches = [_ZH_PAIR.match(line.strip()) for line in text.split("\n")]
    matches = [m if m and not re.search(r"[。，；,;]", m[1]) and not _BLANK.match(m[2]) else None for m in matches]
    if forms:
        matches = [m or _pair(line) for m, line in zip(matches, text.split("\n"))]
    if sum(bool(m) for m in matches) < (least if forms else MIN_PAIRS):
        return None
    units, prose = [], []

    def flush():
        if "\n".join(prose).strip():
            units.extend(_zh_clauses("\n".join(prose)) or (_numbered_clauses("\n".join(prose)) if forms and numbered
                                                             else None)
                         or (_list_units("\n".join(prose)) if fixes and numbered else None)
                         or [{"text": "\n".join(prose).strip(), "element": "text"}])
        prose.clear()
    for line, match in zip(text.split("\n"), matches):
        if match:
            flush()
            units.append({"text": f"{match[1].strip()}: {match[2].strip()}", "element": "field"})
        else:
            prose.append(line)
    flush()
    return units


_ZH_CLAUSE = re.compile(r"(?m)^(?=#{1,6}\s*[一二三四五六七八九十百零]+[、.．])")


def _zh_clauses(text):
    """V2_ZH_LINKING: a Chinese block with two or more numbered headings ("## 十、检验") gives one text unit per
    clause, each starting a new passage (`clause`); the splitter keeps a clause whole when it is short, so six short
    clauses are no longer one passage. Else None."""
    parts = [p for p in _ZH_CLAUSE.split(text) if p.strip()]
    if not zh_text.has_cjk(text) or sum(bool(_ZH_CLAUSE.match(p)) for p in parts) < 2:
        return None
    return [{"text": p.strip(), "element": "text", "clause": True} for p in parts]


_NUMBERED = re.compile(r"(?m)^(?=#{0,6}\s*(?:第[一二三四五六七八九十百零\d]+条|(?:Clause|Section|Article)\s+\d+\b|\d{1,2}\.\s+[A-Z]))")


def _numbered_clauses(text):
    """V2_AMENDMENTS: a block with two or more numbered clauses at line starts ("第一条", "Clause 2", "3. Delivery") gives
    one text unit per clause, each starting a new passage, so that each change of an amendment is its own passage."""
    parts = [p for p in _NUMBERED.split(text) if p.strip()]
    if sum(bool(_NUMBERED.match(p)) for p in parts) < 2:
        return None
    return [{"text": p.strip(), "element": "text", "clause": True} for p in parts]


# V2_LINK_FIXES (1a): a list item by its marker, in any script: a bullet, a number or letter in brackets, a number
# (also a Chinese one) and a dot or a pause mark. Not a decimal number ("1.5 kg") and not a heading.
_LIST_ITEM = re.compile(r"^\s*(?:[-*+•·●○▪■◦‣–—]\s+|[(（]?(?:\d{1,2}|[一二三四五六七八九十]{1,3}|[A-Za-z])[)）]\s*"
                        r"|(?:\d{1,2}|[一二三四五六七八九十]{1,3})[.．、](?!\d)\s*)(?=\S)")


def _list_units(text):
    """V2_LINK_FIXES (1a): a block with two or more list items gives one text unit per item, as a numbered clause
    does; an item runs to the next item. Each item is its own passage (`item` ends the passage after it), except that
    the lines before the first item, a unit of their own, share the passage of the first item: a lead-in costs no
    model call of its own. A list of at most three items that all change a value is not cut (its one passage holds the
    three links of a reply, as today). Else None."""
    groups = []
    for line in text.split("\n"):
        if _LIST_ITEM.match(line) or not groups:
            groups.append([line])
        else:
            groups[-1].append(line)
    groups = [g for g in groups if "\n".join(g).strip()]
    if sum(bool(_LIST_ITEM.match(g[0])) for g in groups) < 2:
        return None
    from .evidence_links import _CHANGE
    items = [g for g in groups if _LIST_ITEM.match(g[0])]
    if len(items) <= 3 and all(_CHANGE.search("\n".join(g)) for g in items):   # up to three changes: one passage, one call, as today
        return None
    lead = not _LIST_ITEM.match(groups[0][0])
    return [{"text": "\n".join(g).strip(), "element": "text", **({"clause": True} if n != int(lead) else {}),
             **({"item": True} if n >= lead else {})} for n, g in enumerate(groups)]


_BEFORE_HEAD = re.compile(r"(?i)^(?:变更前|修改前|调整前|更改前|原|before|original|old|previous|prior|current)")
_AFTER_HEAD = re.compile(r"(?i)^(?:变更后|修改后|调整后|更改后|现|新|after|amended|new|revised|updated)")


# V2_LINK_FIXES (2f): wording that marks a document or a section as a change
_CHANGE_MARK = re.compile(r"(?i)\b(?:amend\w*|chang\w*|variation|addendum)\b|变更|修改|调整|更改|修订|"
                          r"補充協議|补充协议|變更|調整|修訂")


def _cell_kind(cell):
    return "date" if re.search(r"\d{4}\D\d{1,2}\D\d{1,2}|\d{1,2}\D\d{1,2}\D\d{4}", cell) else \
        "number" if _NUMBER.fullmatch(cell.strip()) else "text"


def _change_rows(text, marked=False):
    """V2_AMENDMENTS (F3): a table with one "before" and one "after" column gives one `field` unit per data row: its
    other cells, then "<before header>: <cell> | <after header>: <cell>", so a change and both its values are one
    passage. Else None.
    With `marked` (V2_LINK_FIXES, 2f: the title or the section heading says change) the same cut applies by shape, to a
    table whose header words are not on the lists: three columns, a first column of labels without a digit, and two
    value columns that are both filled and of one kind (date, number or text) in every row and differ in some row.
    A header word that names the old column (or the new one) sets the order; with none, the two cells of a row are joined
    with " ; " (one passage, no old and new value, no `earlier` role)."""
    from .ocr_tables import _SEPARATOR, _pipe_cells
    rows = [_pipe_cells(line) for line in text.split("\n") if line.strip()]
    rows = [r for r in rows if r and not all(_SEPARATOR.match(c) for c in r)]
    head = [c.strip() for c in rows[0]] if rows else []
    before = [i for i, c in enumerate(head) if _BEFORE_HEAD.match(c)]
    after = [i for i, c in enumerate(head) if _AFTER_HEAD.match(c)]
    joint = " | "
    if len(rows) >= 2 and marked and (len(before) != 1 or len(after) != 1 or before == after):
        data = [[c.strip() for c in r] for r in rows[1:]]
        if len(head) != 3 or not all(head) or not all(
                len(r) == 3 and all(r) and not re.search(r"\d", r[0]) and _cell_kind(r[1]) == _cell_kind(r[2]) for r in data) \
                or all(r[1] == r[2] for r in data):
            return None
        first = bool(_BEFORE_HEAD.match(head[1]) or _AFTER_HEAD.match(head[2]))
        second = bool(_BEFORE_HEAD.match(head[2]) or _AFTER_HEAD.match(head[1]))
        before, after = ([2], [1]) if second and not first else ([1], [2])
        joint = " | " if first != second else " ; "   # no header word names the old column: no old and new value, no `earlier`
    if len(rows) < 2 or len(before) != 1 or len(after) != 1 or before == after:
        return None
    (b,), (a,) = before, after
    units = [{"text": " | ".join([c.strip() for i, c in enumerate(r) if i not in (a, b) and c.strip()]
                                 + [f"{head[b]}: {r[b].strip()}{joint}{head[a]}: {r[a].strip()}"]), "element": "field"}
             for r in rows[1:] if len(r) == len(head) and r[a].strip() and r[b].strip()]
    return units or None


def units_from_observations(observations):
    """Transcript segments with speaker and time (citation fields of media_transcript)."""
    units = []
    for item in observations:
        ref = item["citation"]
        units.append({"text": item["quote"], "element": "transcript", "speaker": ref.get("speaker"),
                      "startSeconds": ref.get("startSeconds"), "endSeconds": ref.get("endSeconds")})
    return units


def turn_passages_enabled():
    """V2_TURN_PASSAGES (round 3g, OF-44), off by default: a transcript is cut at speaker turns, not by length."""
    return os.environ.get("V2_TURN_PASSAGES", "").strip().lower() in ("1", "on", "true", "yes")


def _turn_starts(kept, spans, size):
    """V2_TURN_PASSAGES: indices of `kept` where a passage starts. A turn is a run of units of one speaker; a turn
    ending in "?" or "？" (before any closing quote or bracket) keeps the next turn (the answer) with it while both fit. Whole turns are packed up to `size`; a
    longer turn is split by length in `chunk_units` as before. Empty (today's cut) unless every unit is a transcript
    unit with a speaker."""
    if not turn_passages_enabled() or not kept or any(u.get("element") != "transcript" or not u.get("speaker")
                                                      for u in kept):
        return set()
    blocks = [[0, 0]]   # [first, last] unit of a turn, or of a question and its answer
    for i in range(1, len(kept)):
        asked = kept[i - 1]["text"].strip().rstrip("\"'”’)]）」』】》").endswith(("?", "？"))   # also "？" and ?" (review)
        if kept[i]["speaker"] == kept[i - 1]["speaker"] or (
                asked and spans[i]["end"] - spans[blocks[-1][0]]["start"] <= size
                and kept[blocks[-1][0]]["speaker"] == kept[i - 1]["speaker"]):
            blocks[-1][1] = i
        else:
            blocks.append([i, i])
    starts, first = set(), 0
    for lo, hi in blocks:
        if lo and spans[hi]["end"] - spans[first]["start"] > size:
            starts.add(lo)
            first = lo
    return starts


def chunk_units(units, config, *, document_id, name, kind):
    """V1 chunks for the units. A table is never split. Adds order, page, speaker, seconds."""
    text, spans = assemble(units)
    kept = [u for u in units if u.get("text", "").strip()]
    chunks, run = [], []
    turns = _turn_starts(kept, spans, config.size)

    def flush():
        if not run:
            return
        first, last = run[0], run[-1]
        lo = spans[first]["start"]
        doc = {"id": document_id, "name": name, "kind": kind, "text": text[lo:spans[last]["end"]],
               "spans": [{**spans[i], "start": spans[i]["start"] - lo, "end": spans[i]["end"] - lo}
                         for i in range(first, last + 1)]}
        for chunk in chunks_for(doc, config):
            chunk["start"] += lo
            chunk["end"] += lo
            chunk["references"] = [{**r, "start": r["start"] + lo, "end": r["end"] + lo}
                                   for r in chunk["references"]]
            chunks.append(chunk)
        run.clear()

    for i, unit in enumerate(kept):
        if run and (unit.get("segment") != kept[run[-1]].get("segment") or unit.get("clause") or i in turns
                    or kept[run[-1]].get("item")):   # V2_CALL_SEGMENTS: cut at a topic change; V2_ZH_LINKING: a numbered clause starts a passage; V2_TURN_PASSAGES: a turn; V2_LINK_FIXES (1a): a list item ends its passage
            flush()
        element = unit.get("element")
        if element not in ("table", "field"):   # a `field` unit exists only with V2_FIELD_PASSAGES
            run.append(i)
            continue
        flush()
        key = f"{document_id}:{config.model_dump_json()}:{element}:{i}:{unit['text'].strip()}"
        chunks.append({"id": sha256(key.encode()).hexdigest()[:20], "document_id": document_id,
                       "filename": name, "text": unit["text"].strip(), "start": spans[i]["start"],
                       "end": spans[i]["end"], "references": [spans[i]],
                       # a cell of a cut table says so (the page shows a table from it); id and text stay as before
                       "strategy": "table_cell" if unit.get("cell") else f"whole_{element}"})
    flush()
    chunks.sort(key=lambda c: c["start"])
    seen = set()
    for chunk in chunks:   # each run restarts the V1 piece counter: a text repeated later (a page header) got the same id
        if chunk["id"] in seen:
            chunk["id"] = sha256(f"{chunk['id']}:{chunk['start']}".encode()).hexdigest()[:20]   # the first keeps its id
        seen.add(chunk["id"])
    for order, chunk in enumerate(chunks):
        refs = chunk["references"]
        pages = [r["page"] for r in refs if r.get("page") is not None]
        starts = [r["startSeconds"] for r in refs if r.get("startSeconds") is not None]
        ends = [r["endSeconds"] for r in refs if r.get("endSeconds") is not None]
        speakers = list(dict.fromkeys(r["speaker"] for r in refs if r.get("speaker")))
        kinds = {r.get("element", "text") for r in refs}
        chunk.update(order=order, page=min(pages) if pages else None,
                     start_seconds=min(starts) if starts else None,
                     end_seconds=max(ends) if ends else None,
                     speaker=", ".join(speakers) or None,
                     element_kind=kinds.pop() if len(kinds) == 1 else "text")
    return chunks


# ---------------------------------------------------------------- embedder

class MistralEmbedder:
    """`mistral-embed`, 1024 dimensions, batches of 16. The key comes only from the caller."""

    def __init__(self, api_key, *, client=None):
        if not api_key and client is None:
            raise ValueError("an API key is required")
        self.space = EmbeddingSpace(EMBED_MODEL, "provider-alias", EMBED_DIMENSION, "chunk-retrieval")
        self._client = client
        self._key = api_key

    def embed(self, texts):
        if self._client is None:
            from mistralai.client import Mistral
            server = providers.sdk_server_url()
            self._client = Mistral(api_key=self._key, timeout_ms=INGEST_TIMEOUT_MS, **({"server_url": server} if server else {}))   # mistralai 3.8: per-call default
        vectors = []
        for i in range(0, len(texts), BATCH):
            batch = texts[i:i + BATCH]
            response = self._create(batch)
            rows = sorted(response.data, key=lambda r: r.index)
            if [r.index for r in rows] != list(range(len(batch))):
                raise ValueError("embedding batch incomplete")
            vectors.extend(list(r.embedding) for r in rows)
        return vectors


    @telemetry.traced("provider.embed", "EMBEDDING")
    def _create(self, batch):
        """One provider call, repeated after a dropped connection, a timeout or a provider error (bounded: the waits
        of EMBED_BACKOFF). The last error is raised unchanged. An Ask-time embedding (`ASK_TIME`, set by
        `answer_path.query_vector` and `descriptors.load`) gets QUESTION_TIMEOUT_MS per call and the waits of
        QUESTION_BACKOFF instead (A10)."""
        question = ASK_TIME.get()
        limit = {"timeout_ms": QUESTION_TIMEOUT_MS} if question else {}     # else the client's INGEST_TIMEOUT_MS
        for wait in (*(QUESTION_BACKOFF if question else EMBED_BACKOFF), None):
            try:
                return self._client.embeddings.create(model=EMBED_MODEL, inputs=batch, **limit)
            except Exception as error:  # noqa: BLE001 - the SDK raises several types; the message is never logged
                if wait is None:
                    raise
                print(f"embedding retry after {type(error).__name__}; waiting {wait}s", file=sys.stderr, flush=True)
                time.sleep(wait)


EMBED_BACKOFF = (2, 10, 30)   # seconds before each repeat of one embedding batch
# A10: every provider call has a time limit (mistralai 3.8 `timeout_ms`): documents 120 s per call with EMBED_BACKOFF; a
# question at Ask time 20 s and one repeat after 1 s (worst case about 41 s, inside the 180 s Ask limit)
INGEST_TIMEOUT_MS, QUESTION_TIMEOUT_MS, QUESTION_BACKOFF = 120_000, 20_000, (1,)
ASK_TIME = contextvars.ContextVar("ask_time_embedding", default=False)    # set while Ask waits: the short limit


def configured_embedder(environ):
    key = environ.get("MISTRAL_API_KEY", "").strip()
    return MistralEmbedder(key) if key else None


# ---------------------------------------------------------------- table

def _q(value):
    return "'" + str(value).replace("'", "''") + "'"


def _ts(moment):
    return "timestamp '" + moment.strftime("%Y-%m-%d %H:%M:%S.%f") + "'"


def _schema(dimension):
    import pyarrow as pa
    s, i = pa.string(), pa.int64()
    return pa.schema([
        ("chunk_id", s), ("workspace_id", s), ("scope", s), ("source_id", s), ("source_revision", s),
        ("content_hash", s), ("order", i), ("page", i), ("start_offset", i), ("end_offset", i),
        ("start_seconds", pa.float64()), ("end_seconds", pa.float64()), ("speaker", s),
        ("element_kind", s), ("chunk_strategy", s), ("chunk_size", i), ("chunk_overlap", i),
        ("chunker_revision", s), ("text", s), ("labels", pa.list_(s)),
        ("catalog_entry_id", s), ("catalog_version", s),
        ("embedding_space", s), ("vector", pa.list_(pa.float32(), dimension)),
        ("embed_status", s), ("embed_reason", s), ("created_at", pa.timestamp("us", tz="UTC")),
        (CJK_TEXT, s), (LABEL_TEXT, s),
        ("modality", s), ("region", pa.list_(pa.float64())), ("media_id", s),   # add_columns appends at the end too
    ])


def _chunker_revision():
    try:
        return "v1-chunking+mistralai-search-toolkit==" + metadata.version("mistralai-search-toolkit")
    except metadata.PackageNotFoundError:
        return "v1-chunking"


class ChunkIndex:
    def __init__(self, root, space):
        import lancedb
        self.space, self.root = space, Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        manifest = self.root / "embedding-space.json"
        if manifest.exists() and json.loads(manifest.read_text()) != self._space_dict():
            raise ValueError("embedding space mismatch")
        self.db = lancedb.connect(str(self.root / "lance"))
        schema = _schema(space.dimension)
        try:
            self.table = self.db.open_table(TABLE)
        except ValueError:   # no table yet
            self.table = self.db.create_table(TABLE, schema=schema)
        # a table written before CJK_TEXT or LABEL_TEXT existed opens unchanged; `build_indexes` adds the columns
        missing = self._check(schema, space)
        if missing & set(EVIDENCE):   # after every check, so a mismatch writes nothing
            try:
                self.table.add_columns([schema.field(n) for n in EVIDENCE if n in missing])
            except (RuntimeError, ValueError):   # the other opener added them first: open again, check once more
                self.table = self.db.open_table(TABLE)
                if self._check(schema, space) & set(EVIDENCE):
                    raise
        from .media_store import MediaStore
        self.media = MediaStore(self.db)
        atomic_json(manifest, self._space_dict())
        (self.root / "artifacts").mkdir(exist_ok=True)

    def _check(self, schema, space):
        """The names the table lacks; raises on a mismatch. Only the optional columns may be missing."""
        have, want = ({(f.name, str(f.type)) for f in x} for x in (self.table.schema, schema))
        missing = {name for name, _ in want - have}
        if not have <= want or missing - {CJK_TEXT, LABEL_TEXT, *EVIDENCE}:
            raise ValueError("persisted chunk schema mismatch")
        if self.table.count_rows(f"embedding_space IS NOT NULL AND embedding_space != {_q(space.identity)}"):
            raise ValueError("persisted row embedding space mismatch")
        return missing

    def _space_dict(self):
        from dataclasses import asdict
        return asdict(self.space)

    def artifact(self, content_hash):
        """The assembled extraction text that chunk offsets refer to."""
        if not re.fullmatch("[a-f0-9]{64}", content_hash):
            raise ValueError("invalid content hash")
        return (self.root / "artifacts" / content_hash).read_text()

    # -- write
    def ingest(self, *, source_id, revision, **options):
        text, rows, status = self.rows(source_id=source_id, revision=revision, **options)
        return {**self.write(source_id, revision, text, rows), "embedding": status}

    def rows(self, *, scope, source_id, revision, units, kind, config=None, embedder=None,
             labels=(), name=None, modality=None, media_id=None):
        """(assembled text, rows, embedding status) of one source. Nothing is written."""
        if not scope or not source_id or not re.fullmatch("[a-f0-9]{64}", revision):
            raise ValueError("scope, source id and a sha256 revision are required")
        config = config or ChunkConfig()
        text, _ = assemble(units)
        content_hash = sha256(text.encode()).hexdigest()
        chunks = chunk_units(units, config, document_id=f"{source_id}@{revision}",
                             name=name or source_id, kind=kind)
        vectors, status = self._embed(embedder, [c["text"] for c in chunks])
        revision_tag = _chunker_revision()
        rows = []
        for chunk, vector in zip(chunks, vectors):
            rows.append({
                "chunk_id": chunk["id"], "workspace_id": scope, "scope": scope, "source_id": source_id,
                "source_revision": revision, "content_hash": content_hash, "order": chunk["order"],
                "page": chunk["page"], "start_offset": chunk["start"], "end_offset": chunk["end"],
                "start_seconds": chunk["start_seconds"], "end_seconds": chunk["end_seconds"],
                "speaker": chunk["speaker"], "element_kind": chunk["element_kind"],
                "chunk_strategy": chunk["strategy"], "chunk_size": config.size,
                "chunk_overlap": config.overlap, "chunker_revision": revision_tag, "text": chunk["text"],
                "labels": sorted({lab["definitionId"] for lab in labels
                                  if lab.get("quote") and lab["quote"] in chunk["text"]}),
                "catalog_entry_id": None, "catalog_version": None,
                "embedding_space": self.space.identity if vector else None, "vector": vector,
                "embed_status": "embedded" if vector else "not embedded",
                "embed_reason": None if vector else status["reason"], "created_at": None, CJK_TEXT: chunk["text"],
                LABEL_TEXT: None, "modality": ((modality or "text") if chunk["start_seconds"] is not None
                                           or chunk["element_kind"] == "transcript" else "text") if media_id else None,
                "region": None,
                "media_id": media_id,
            })
        return text, rows, status

    def write(self, source_id, revision, text, rows):
        """Store the rows of `rows` as the source's only rows."""
        import pyarrow as pa
        now = datetime.now(timezone.utc)
        (self.root / "artifacts" / sha256(text.encode()).hexdigest()).write_text(text)
        rows = [{**row, "created_at": now} for row in rows]
        table = self.table
        # Add first, then drop every older row of the source (all revisions, all settings): a failed add leaves
        # the previous rows readable. ponytail: a crash between the two steps leaves old and new rows together
        # until the next ingest; a Lance transaction API would close that window.
        if rows:
            table.add(pa.Table.from_pylist(rows, schema=table.schema))
        table.delete(f"source_id = {_q(source_id)} AND created_at < {_ts(now)}")
        self.build_indexes()
        tag = self._tag(source_id, revision)
        if tag in table.tags.list():
            table.tags.update(tag, table.version)
        else:
            table.tags.create(tag, table.version)
        return {"status": "saved", "rows": len(rows), "version": table.version, "tag": tag}

    def remove(self, source_id):
        """Delete the rows, the text and the tags of one source.
        ponytail: older Lance versions keep the bytes on disk until compaction; nothing reads them."""
        self.media.remove(source_id)
        rows = self.table.search().where(f"source_id = {_q(source_id)}").select(["content_hash"]).limit(100000).to_list()
        self.table.delete(f"source_id = {_q(source_id)}")
        for content in {r["content_hash"] for r in rows}:
            if not self.table.count_rows(f"content_hash = {_q(content)}"):
                (self.root / "artifacts" / content).unlink(missing_ok=True)
        prefix = self._tag(source_id, "")
        for tag in [t for t in self.table.tags.list() if t.startswith(prefix)]:
            self.table.tags.delete(tag)

    def add_labels(self, chunk_id, definition_ids):
        """Union more definition ids into one chunk's labels (the interpreter's selections)."""
        rows = self.table.search().where(f"chunk_id = {_q(chunk_id)}").limit(1).to_list()
        if rows and (new := sorted(set(rows[0]["labels"] or []) | set(definition_ids))) != list(rows[0]["labels"] or []):
            self.table.update(where=f"chunk_id = {_q(chunk_id)}", values={"labels": new})

    def set_labels(self, labels, label_text=None):
        """Replace the labels of every row with `labels` ({chunk id: definition and concept ids}; a row not named gets
        none) and, with `label_text` ({chunk id: names}), the LABEL_TEXT column (else it is emptied). Stored rows only:
        no OCR, link or embedding. The indexes are rebuilt."""
        import pyarrow as pa
        self.build_indexes()          # adds LABEL_TEXT to an older table
        ids = [r["chunk_id"] for r in self.table.search().select(["chunk_id"]).limit(10_000_000).to_list()]
        update = pa.Table.from_pylist(
            [{"chunk_id": i, "labels": sorted(labels.get(i) or ()), LABEL_TEXT: (label_text or {}).get(i)} for i in ids],
            schema=pa.schema([("chunk_id", pa.string()), ("labels", pa.list_(pa.string())), (LABEL_TEXT, pa.string())]))
        if ids:
            self.table.merge_insert("chunk_id").when_matched_update_all().execute(update)
        return self.build_indexes()

    def _embed(self, embedder, texts):
        none = [None] * len(texts)
        if not texts:
            return [], {"status": "embedded"}
        if embedder is None:
            return none, {"status": "not embedded", "reason": "no_embedder_configured"}
        try:
            vectors = embedder.embed(texts)
            if len(vectors) != len(texts) or any(
                    len(v) != self.space.dimension or not all(math.isfinite(x) for x in v) for v in vectors):
                raise ValueError("wrong embedding shape")
        except Exception as error:  # a dependency failure must never lose the chunks
            return none, {"status": "not embedded", "reason": type(error).__name__}
        return [[float(x) for x in v] for v in vectors], {"status": "embedded"}

    # ponytail: rebuilds every index per ingest (replace=True); incremental optimize if ingest volume grows.
    def build_indexes(self):
        from lancedb.index import FTS, BTree, IvfFlat, LabelList
        table, built = self.table, []
        if not table.count_rows():
            return {"built": built, "vector": {"status": "empty", "threshold": VECTOR_INDEX_MIN_ROWS}}
        if CJK_TEXT not in table.schema.names:   # re-index of an older table: stored rows only, no OCR, link or embedding
            table.add_columns({CJK_TEXT: "text"})
        if LABEL_TEXT not in table.schema.names:
            table.add_columns({LABEL_TEXT: "CAST(NULL AS STRING)"})
        # ponytail: one build worker. With several, the ranking changed between rebuilds of the same rows (measured:
        # up to 5 of 104 Chinese test pairs at rank 10); parallel builds if a large table makes this slow.
        table.create_index("text", config=FTS(with_position=True, num_workers=1), replace=True)
        table.create_index(CJK_TEXT, config=FTS(with_position=True, base_tokenizer="icu", num_workers=1), replace=True)
        built += ["fts", "fts:" + CJK_TEXT]
        if table.count_rows(f"{LABEL_TEXT} IS NOT NULL"):
            table.create_index(LABEL_TEXT, config=FTS(with_position=True, base_tokenizer="icu", num_workers=1), replace=True)
            built.append("fts:" + LABEL_TEXT)
        table.create_index("labels", config=LabelList(), replace=True)
        built.append("labels")
        for column in ("scope", "source_id"):
            table.create_index(column, config=BTree(), replace=True)
            built.append("scalar:" + column)
        embedded = table.count_rows("vector IS NOT NULL")
        vector = {"status": "exact_search", "threshold": VECTOR_INDEX_MIN_ROWS, "embedded_rows": embedded}
        if embedded >= VECTOR_INDEX_MIN_ROWS:
            table.create_index("vector", config=IvfFlat(distance_type="cosine"), replace=True)
            vector["status"] = "built"
            built.append("vector")
        return {"built": built, "vector": vector}

    # -- read
    @staticmethod
    def _tag(source_id, revision):
        return f"ingest-{sha256(source_id.encode()).hexdigest()[:16]}-{revision[:16]}"

    @staticmethod
    def _clean(rows):
        return [{k: v.isoformat() if isinstance(v, datetime) else v for k, v in row.items()
                 if k not in ("vector", CJK_TEXT, LABEL_TEXT) and not k.startswith("_")
                 and not (k in EVIDENCE and v is None)} for row in rows]

    def read(self, scope, source_id):
        where = f"scope = {_q(scope)} AND source_id = {_q(source_id)}"
        return sorted(self._clean(self.table.search().where(where).limit(100000).to_list()),
                      key=lambda r: r["order"])

    def read_revision(self, source_id, revision):
        """Rows exactly as they stood when that revision was ingested (Lance tag)."""
        tag = self._tag(source_id, revision)
        if tag not in self.table.tags.list():
            raise KeyError("revision was never ingested")
        old = self.db.open_table(TABLE)
        old.checkout(tag)
        where = f"source_id = {_q(source_id)} AND source_revision = {_q(revision)}"
        return sorted(self._clean(old.search().where(where).limit(100000).to_list()), key=lambda r: r["order"])

    def search(self, scopes, text, vector=None, *, exclude_sources=(), limit=10):
        """Hybrid (vector + full text, RRF) when a vector is given, keyword-only otherwise.

        Scope is a mandatory pre-filter. The caller derives scopes and withheld sources from the principal.
        """
        if not scopes or not 1 <= limit <= 100:
            raise ValueError("scope and bounded limit required")
        if vector is not None:
            self._check_vector(vector)
        where = f"scope IN ({', '.join(_q(s) for s in scopes)})"
        if exclude_sources:
            where += f" AND source_id NOT IN ({', '.join(_q(s) for s in exclude_sources)})"
        if not self.table.count_rows():
            return {"mode": "keyword", "rows": []}
        text = (text or "").strip()
        cols = [n for n in self.table.schema.names if n not in ("vector", CJK_TEXT, LABEL_TEXT)]
        by_text, rejected = None, None
        if text:
            # A query the text index rejects (a phrase on an index without positions, a syntax error) costs the text
            # leg only: the result says so, never raises.
            try:
                column = CJK_TEXT if zh_text.has_cjk(text) and CJK_TEXT in self.table.schema.names else "text"
                by_text = (self.table.search(text, query_type="fts", fts_columns=column).where(where, prefilter=True)
                           .select(cols).with_row_id(True).limit(limit).to_arrow())
            except Exception as error:  # noqa: BLE001 - Lance raises several types for a rejected query
                rejected = type(error).__name__
        extra = {"rejected": rejected} if rejected else {}
        if vector is not None:
            by_vector = (self.table.search(vector).where(where + " AND vector IS NOT NULL", prefilter=True)
                         .select(cols).with_row_id(True).limit(limit).to_arrow())
            if by_text is None:
                return {"mode": "vector", "rows": self._clean(by_vector.to_pylist()), **extra}
            # Two legs fused with LanceDB's RRFReranker. The built-in hybrid query fails on rows whose
            # vector is null (not embedded), so the legs run separately and never select the vector.
            from lancedb.rerankers import RRFReranker
            fused = RRFReranker().rerank_hybrid(text, by_vector, by_text).to_pylist()
            # N1 S4: equal fused scores are ordered by source id, then chunk id, the same on every call
            fused.sort(key=lambda r: (-(r.get("_relevance_score") or 0), str(r.get("source_id")), str(r.get("chunk_id"))))
            return {"mode": "hybrid", "rows": self._clean(fused[:limit])}
        if by_text is None:
            return {"mode": "none", "rows": [], **extra}
        return {"mode": "keyword", "rows": self._clean(by_text.to_pylist())}

    # Fusion "rrf": chosen on the development pairs by the rule of concept_search.FUSION ("keep:3" lowered Chinese
    # recall below plain fusion here; scratchpad cs1, 26 November 2026).
    def search_concept(self, concepts, words, scopes, *, vector=None, exclude_sources=(), limit=10, label_text=False,
                       fusion="rrf", depth=50):
        """Passages about known concepts (plan 2026-11-26-v2-5-concept-search, L2 b). `concepts`: descriptor rows
        (`concept_search.search_descriptors` candidates). Three kinds of leg, fused by `concept_search.fuse`:
          label    passages labelled with a concept or a definition it resolves to (ranked by meaning when a vector
                   is given); never an exclusive filter;
          words    full-text search with the question's words (the column of their language);
          synonyms full-text search with every name of the concepts, both languages (English and Chinese columns);
          label_text with `label_text`, the question words and names on the LABEL_TEXT column;
          meaning  vector search.
        Each row says which legs found it (`legs`: {leg: rank}). Scope and withheld sources are pre-filters of every leg."""
        from .concept_search import _clean, _cosine, fuse
        if not scopes or not 1 <= limit <= 100:
            raise ValueError("scope and bounded limit required")
        if vector is not None:
            self._check_vector(vector)
        where = f"scope IN ({', '.join(_q(s) for s in scopes)})"
        if exclude_sources:
            where += f" AND source_id NOT IN ({', '.join(_q(s) for s in exclude_sources)})"
        if not self.table.count_rows():
            return {"rows": []}
        names = self.table.schema.names
        cols = [n for n in names if n not in (CJK_TEXT, LABEL_TEXT)]
        legs, rows, extra = {}, {}, {}
        ids = list(dict.fromkeys(i for c in concepts for i in (c["id"], *(c.get("resolves_to") or ()))))
        if ids:
            hits = (self.table.search().where(where + f" AND array_has_any(labels, [{', '.join(_q(i) for i in ids)}])",
                                              prefilter=True).select(cols).limit(depth).to_list())
            if vector is not None:
                hits.sort(key=lambda h: -(_cosine(vector, h.get("vector")) or -2))
            legs["label"] = [h["chunk_id"] for h in hits]
            rows.update({h["chunk_id"]: h for h in hits})
        words = _clean(words or "")
        terms = [n for c in concepts for n in (c.get("label_en"), c.get("label_zh"), *(c.get("synonyms") or ()),
                                               *(c.get("value_synonyms") or ())) if n]
        terms = [t for t in dict.fromkeys(map(_clean, terms)) if t and t != words]
        # the question's own words are a leg of their own, so the concept's many names cannot dilute a strong hit
        queries = [("words", CJK_TEXT if zh_text.has_cjk(words) else "text", words),
                   ("synonyms", "text", " ".join(t for t in terms if not zh_text.has_cjk(t))),
                   ("synonyms", CJK_TEXT, " ".join(t for t in terms if zh_text.has_cjk(t)))]
        if label_text and LABEL_TEXT in names:
            queries.append(("label_text", LABEL_TEXT, " ".join([words, *terms])))
        for leg, column, query in queries:
            if not query or column not in names:
                continue
            try:
                hits = (self.table.search(query, query_type="fts", fts_columns=column).where(where, prefilter=True)
                        .select(cols).limit(depth).to_list())
            except Exception as error:  # noqa: BLE001 - a rejected query costs its leg only
                extra["rejected"] = type(error).__name__
                continue
            legs[leg] = fuse({leg: legs.get(leg, []), column: [h["chunk_id"] for h in hits]}, "rrf")
            legs[leg] = [i for i, _, _ in legs[leg]]
            for h in hits:
                rows.setdefault(h["chunk_id"], h)
        if vector is not None:
            hits = (self.table.search(vector).where(where + " AND vector IS NOT NULL", prefilter=True)
                    .select(cols).limit(depth).to_list())
            legs["meaning"] = [h["chunk_id"] for h in hits]
            for h in hits:
                rows.setdefault(h["chunk_id"], h)
        out = []
        for ident, score, ranks in fuse(legs, fusion, keyword=("words", "synonyms", "label_text"))[:limit]:
            out.append({**self._clean([rows[ident]])[0], "score": score, "legs": ranks})
        return {"rows": out, **extra}

    def _check_vector(self, vector):
        if len(vector) != self.space.dimension or not all(math.isfinite(x) for x in vector):
            raise ValueError("wrong embedding space or dimension")


def visible(workspace, principal, source_id):
    """Same rule as `MappedEvidence._visible_key`: dataset, source and model source must be visible."""
    return (workspace["id"] in principal["datasets"] and source_id not in principal["withheld"]
            and workspace["knowledge"]["structured"]["modelSource"] not in principal["withheld"])


def modality_of(row):
    return row.get("modality") or "text"


def locator(row):
    """Where a unit sits in its stored original, or None for a row without one (every row written before 2B)."""
    if not row.get("media_id"):
        return None
    found = {k: row.get(k) for k in ("media_id", "page", "start_seconds", "end_seconds", "region")}
    return {k: list(v) if k == "region" else v for k, v in found.items() if v is not None}
