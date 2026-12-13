"""Output A: evidence links, up to three per chunk, stored in private PostgreSQL.

A link says which definition a chunk is about, how (`states_value_of` or `is_about`), the value, unit and period
the chunk states, and an entity key when an exact identifier is present. Retrieval proposes 12 candidates, an
interpreter model selects or abstains, deterministic guards check the reply. Without a working interpreter the
link is stored as `degraded`: candidates kept, nothing selected. A chunk the model finds no counterpart for is
stored once with no definition and relation `none`, so the abstention is auditable. A chunk past the configured
limit (`V2_MAX_LINKED_CHUNKS`) is stored as `not_processed`: every chunk has a record.
Each link keeps the selected `definition_id` and adds `canonical_definition_id`: the primary-key field that a
declared many-to-one relationship reaches from the selected field (a field with none is its own canonical id).

Human mapping corrections overlay the stored links when they are read, as `corrected` or `rejected`.
"""

from semantic_pipeline_v2.model_cache import load_yaml
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
from pathlib import Path
import re
import threading

import yaml

from .interpreter import (BATCH_VERSION, COVERAGE_VERSION, GROUPS_VERSION, LABEL_VERSION, MAX_CAP, MAX_GROUP, MAX_LINKS, PROMPT_VERSION, PROMPTS, RESTATE_VERSION, ROLES, SHORTLIST_VERSION,
                          ChatError, InterpreterError, _in_passage, _norm, apply_guards)
from . import foundation as fd
from . import key_match
from . import link_measures as lm
from . import telemetry
from .chunk_index import _LIST_ITEM, field_passages_enabled
from . import zh_text
from .semantic_store import _jsonb, _lit, _opt

K = 12  # candidates of variant V12 and the default cut of the retrieval legs
# Candidate stage (action P2g). Methods, frozen on 2026-11-21:
#   lexical, vector      one leg alone, top 12, full cards, one deciding call
#   hybrid12 (was V12)   both legs, top 12: the behaviour before P2g
#   hybrid30, hybrid50   both legs, top 30 or 50 full cards, one deciding call
#   expanded             the model restates the passage in business terms (prompt restate-v1); hybrid retrieval over
#                        passage plus restatement, top 12; a bad reply falls back to plain hybrid (counted in notes)
#   two_step (was V2S)   a wide compact list (the whole catalog at or below WHOLE_CATALOG_MAX definitions, else the
#                        top POOL by retrieval); the model shortlists at most five ids (prompt shortlist-v1); the
#                        decision sees the full cards of the shortlist only. The default.
VARIANTS = {"lexical": 12, "vector": 12, "hybrid12": 12, "hybrid30": 30, "hybrid50": 50, "expanded": 12, "two_step": None}
ALIASES = {"V12": "hybrid12", "V30": "hybrid30", "V50": "hybrid50", "V2S": "two_step"}
LEGS = {"lexical": ("lexical",), "vector": ("vector",)}  # every other method uses both legs
DEFAULT_VARIANT, POOL, WHOLE_CATALOG_MAX, EXTRA = "two_step", 60, 150, 0
MAX_STORED = 50  # at most this many candidates and scores are stored per link
FORM_BATCH = 8   # V2_FOUNDATION (round 3b): field passages of one form per deciding call; V2_FORM_BATCH=1 asks one by one


def candidate_settings(variant=None, pool=None, whole_max=None, extra=None):
    """Arguments first, then V2_CANDIDATE_VARIANT, V2_SHORTLIST_POOL, V2_WHOLE_CATALOG_MAX, V2_SHORTLIST_EXTRA, then defaults.
    `extra` adds that many top retrieval candidates to a non-empty shortlist."""
    def number(value, name, default):
        try:
            return max(0, int(value if value is not None else os.environ.get(name, "")))
        except ValueError:
            return default

    variant = variant or os.environ.get("V2_CANDIDATE_VARIANT", "").strip() or DEFAULT_VARIANT
    variant = ALIASES.get(variant, variant)
    if variant not in VARIANTS:
        raise ValueError(f"unknown candidate variant {variant!r}; use one of {', '.join(VARIANTS)}")
    return {"variant": variant, "pool": number(pool, "V2_SHORTLIST_POOL", POOL) or POOL,
            "whole_max": number(whole_max, "V2_WHOLE_CATALOG_MAX", WHOLE_CATALOG_MAX),
            "extra": number(extra, "V2_SHORTLIST_EXTRA", EXTRA)}
MAX_LINKED_CHUNKS = 256  # default; covers every current demo source. One model call per chunk.
STATUSES = ("proposed", "degraded", "corrected", "rejected", "not_processed")
CONTRACT = ("chunk_id", "source_id", "source_revision", "span", "definition_id", "canonical_definition_id", "relation",
            "stated_value", "unit", "period", "entity_key", "entity_keys", "interpretation", "candidates", "scores", "method",
            "model_revision", "status", "actor", "recorded_at")


def form_batch():
    try:
        return max(1, int(os.environ.get("V2_FORM_BATCH", "").strip() or FORM_BATCH))
    except ValueError:
        return FORM_BATCH


def max_linked_chunks():
    """Chunks interpreted per source: `V2_MAX_LINKED_CHUNKS`, else the default."""
    try:
        return max(0, int(os.environ.get("V2_MAX_LINKED_CHUNKS", "")))
    except ValueError:
        return MAX_LINKED_CHUNKS

_DDL = """
    CREATE TABLE IF NOT EXISTS v2_evidence_links (
        link_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        dataset text NOT NULL,
        chunk_id text NOT NULL,
        source_id text NOT NULL,
        source_revision text NOT NULL,
        span jsonb NOT NULL,
        definition_id text,
        canonical_definition_id text,
        relation text NOT NULL CHECK (relation IN ('states_value_of', 'is_about', 'none')),
        stated_value text,
        unit text,
        period text,
        entity_key text NOT NULL DEFAULT 'unresolved',
        entity_keys jsonb NOT NULL DEFAULT '[]'::jsonb,
        interpretation text,
        candidates jsonb NOT NULL,
        scores jsonb NOT NULL,
        method text NOT NULL,
        model_revision text,
        status text NOT NULL,
        actor text NOT NULL,
        notes jsonb NOT NULL DEFAULT '{}'::jsonb,
        recorded_at timestamptz NOT NULL DEFAULT now()
    );
    -- idempotent migration of the one-link-per-chunk table: new column, wider status check, one link per definition
    -- (since 2026-11-24 per definition and stated record: the index `v2_evidence_links_one_per_record` below)
    ALTER TABLE v2_evidence_links ADD COLUMN IF NOT EXISTS canonical_definition_id text;
    ALTER TABLE v2_evidence_links ADD COLUMN IF NOT EXISTS entity_keys jsonb NOT NULL DEFAULT '[]'::jsonb;
    ALTER TABLE v2_evidence_links DROP CONSTRAINT IF EXISTS v2_evidence_links_dataset_chunk_id_key;
    ALTER TABLE v2_evidence_links DROP CONSTRAINT IF EXISTS v2_evidence_links_status_check;
    ALTER TABLE v2_evidence_links ADD CONSTRAINT v2_evidence_links_status_check
        CHECK (status IN ('proposed', 'degraded', 'corrected', 'rejected', 'not_processed'));
    CREATE INDEX IF NOT EXISTS v2_evidence_links_source ON v2_evidence_links (dataset, source_id);
    -- 2026-11-24 stated records (V2_LINK_GROUPS): two nullable columns; one definition may appear once per record of a
    -- chunk. The old index is replaced, never a row. Every statement is safe to run again.
    ALTER TABLE v2_evidence_links ADD COLUMN IF NOT EXISTS record_group text;
    ALTER TABLE v2_evidence_links ADD COLUMN IF NOT EXISTS record_role text;
    ALTER TABLE v2_evidence_links DROP CONSTRAINT IF EXISTS v2_evidence_links_role_check;
    ALTER TABLE v2_evidence_links ADD CONSTRAINT v2_evidence_links_role_check
        CHECK (record_role IN ('subject', 'reference', 'earlier', 'hypothetical'));
    CREATE UNIQUE INDEX IF NOT EXISTS v2_evidence_links_one_per_record
        ON v2_evidence_links (dataset, chunk_id, COALESCE(definition_id, ''), COALESCE(record_group, ''));
    DROP INDEX IF EXISTS v2_evidence_links_one_per_definition;
"""
RECORD_FIELDS = ("record_group", "record_role")   # absent from a read when null, so older readers see the same records


# ---------------------------------------------------------------- entity keys

_KEY_SUFFIX = ("ID", "Number")
_SNAKE_KEY = re.compile(r"(?:^|_)(?:id|no|number)$")   # supplier_id, order_no, part_number and a bare id


def _is_key(column):
    """A key column by name: CamelCase ID/Number (SalesOrderID) or a snake_case _id/_no/_number (or a bare id)."""
    return column.endswith(_KEY_SUFFIX) or bool(_SNAKE_KEY.search(column))


def _stem(column):
    """The key column without its ID/Number suffix: SalesOrder for SalesOrderID, sales_order for sales_order_id."""
    if column.endswith(_KEY_SUFFIX):
        return re.sub(r"(ID|Number)$", "", column)
    return _SNAKE_KEY.sub("", column)


def _initials(column):
    """"SO" for SalesOrderID or sales_order_id: the first letters of a key column of two or more words."""
    if not column.endswith(_KEY_SUFFIX) and _SNAKE_KEY.search(column):
        words = [w for w in _stem(column).split("_") if w]
        return "".join(w[0].upper() for w in words) if len(words) > 1 else None
    words = re.findall(r"[A-Z][a-z]*", re.sub(r"(ID|Number)$", "", column))
    return "".join(w[0] for w in words) if len(words) > 1 else None


def _spaced_name(column):
    sep = r"[\s_]?" if "_" in column else r"\s?"     # a snake_case name may be written with its underscore
    return sep.join(re.findall(r"[A-Z][a-z]*|[a-z]+", column)) or column


class EntityKeys:
    """Exact identifiers only. A name never resolves; a bare number resolves only after its column label."""

    def __init__(self, workspace, data_dir=None):
        from .definition_cards import ROOT
        from .workspace import FACTORY, FINANCE_PROJECTIONS, NPI

        structured = workspace["knowledge"]["structured"]
        source = next(s for s in workspace["sources"] if s["id"] == structured["modelSource"])
        model = load_yaml((ROOT / source["citation"]["path"]).read_bytes())
        self.keys = {d["name"]: [c for c in d.get("primary_key") or [] if _is_key(c)]
                     for d in model.get("datasets", [])}
        self.single_key = {d["name"]: d["primary_key"][0] for d in model["datasets"] if len(d.get("primary_key") or []) == 1}
        self.parents = {}  # (table, column) -> the primary-key (table, column) a declared relationship reaches
        for rel in model.get("relationships", []):
            target = set(next((d.get("primary_key") or [] for d in model["datasets"] if d["name"] == rel["to"]), []))
            for f, t in zip(rel["from_columns"], rel["to_columns"]):
                if t in target and (rel["from"], f) != (rel["to"], t):
                    self.parents.setdefault((rel["from"], f), (rel["to"], t))
        self.children = {}  # table -> [(fk column, parent table, parent key column)] for ID/Number columns
        for (table, column), (parent, key) in self.parents.items():
            if _is_key(column):
                self.children.setdefault(table, []).append((column, *self._canon(parent, key)))
        self.dir = Path(data_dir) if data_dir else (
            FINANCE_PROJECTIONS if workspace["id"] == "financial-services"
            else ROOT / NPI / "data" / "csv" if workspace["id"] == "vehicle-npi" else ROOT / FACTORY / "data" / "csv")
        self._values, self._rows, self._labels, self._unique = {}, {}, None, {}
        self.fields = {d["name"]: [f["name"] for f in d.get("fields") or []] for d in model.get("datasets", [])}
        self._business = None
        self.model, self.foundation = model, None   # V2_FOUNDATION: build_links sets the given foundation of the source

    def _canon(self, table, column):
        seen = set()
        while (table, column) in self.parents and (table, column) not in seen and self.single_key.get(table) != column:
            seen.add((table, column))
            table, column = self.parents[table, column]
        return table, column

    def canonical_id(self, ident):
        """The primary-key field a field id reaches through declared relationships; any other id is its own.
        A field that is the whole single-column primary key of its table already identifies that entity."""
        head, table, column = ident.rsplit("/", 2)
        if not head.endswith("/field"):
            return ident
        table, column = self._canon(table, column)
        return f"{head}/{table}/{column}"

    def values(self, table, column):
        if (table, column) not in self._values:
            found = set()
            path = self.dir / f"{table}.csv"
            if path.is_file() and not path.is_symlink():
                with path.open(encoding="utf-8", newline="") as stream:
                    reader = csv.reader(stream)      # one column by position: a whole-table DictReader is 3x slower
                    head = next(reader, [])
                    at = head.index(column) if column in head else None
                    found = {row[at] for row in reader if at is not None and len(row) > at and row[at]}
            self._values[table, column] = found
        return self._values[table, column]

    def is_unique(self, table, column):
        """True when every non-empty value of the column occurs once in the table: a value then names one record."""
        if (table, column) not in self._unique:
            path = self.dir / f"{table}.csv"
            held = []
            if path.is_file() and not path.is_symlink():
                with path.open(encoding="utf-8", newline="") as stream:
                    reader = csv.reader(stream)
                    head = next(reader, [])
                    at = head.index(column) if column in head else None
                    held = [row[at] for row in reader if at is not None and len(row) > at and row[at]]
            self._unique[table, column] = bool(held) and len(held) == len(set(held))    # unreadable or empty: not known to be unique
        return self._unique[table, column]

    def row(self, table, column, value):
        """The first data row of the table whose key column has this value."""
        if (table, column) not in self._rows:
            rows = {}
            path = self.dir / f"{table}.csv"
            if path.is_file() and not path.is_symlink():
                with path.open(encoding="utf-8", newline="") as stream:
                    for r in csv.DictReader(stream):
                        rows.setdefault(r.get(column), r)
            self._rows[table, column] = rows
        return self._rows[table, column].get(value)

    def rows(self, table):
        """Every data row of one table, read once."""
        if (table, None) not in self._rows:
            path, rows = self.dir / f"{table}.csv", []
            if path.is_file() and not path.is_symlink():
                with path.open(encoding="utf-8", newline="") as stream:
                    rows = list(csv.DictReader(stream))
            self._rows[table, None] = rows
        return self._rows[table, None]

    def _label_patterns(self):
        """Per own key column: a pattern for `<entity word>[ ID][:#] <number>`. The words come from the model:
        the key column without its ID/Number suffix and the last part of the table name. A word that only
        names the last part of the key (order, entity) is weak: it counts when one column holds the number."""
        if self._labels is None:  # built aside and assigned whole: parallel chunks never see a half-built list
            labels, weak, zh_labels = [], {}, []
            for table, columns in self.keys.items():
                for column in columns:
                    if self._canon(table, column) != (table, column):
                        continue
                    stem = _stem(column)
                    last = re.findall(r"[A-Z][a-z]*|[a-z]+", stem)[-1:] if stem else []
                    strong = [w for w in (stem, table.rsplit("_", 1)[-1]) if w]
                    weak_words = [w.lower() for w in last if w != stem]
                    tail = r"(?:\s?(?:ID|Number|No))?\s*[:#]?\s*(\d+)\b"
                    pat = lambda words: re.compile(  # noqa: E731
                        r"(?i)(?<![A-Za-z])(?:" + "|".join(_spaced_name(w) for w in words) + r")s?" + tail)
                    labels.append((table, column, pat(strong) if strong else None,
                                   pat(weak_words) if weak_words else None))
                    # V2_ZH_LINKING: the same words in Chinese (订单 51131, 供应商编号 1518), from a general glossary
                    snake = not column.endswith(_KEY_SUFFIX)    # supplier_id: the glossary keys are capitalised words
                    zh_strong = [zh_text.ENTITY_WORDS[g] for w in strong
                                 for g in ((w, w.capitalize()) if snake else (w,)) if g in zh_text.ENTITY_WORDS]
                    zh_weak = [zh_text.ENTITY_WORDS[w.capitalize()] for w in weak_words
                               if w.capitalize() in zh_text.ENTITY_WORDS]
                    zh_pat = lambda alts: re.compile("(?:" + "|".join(alts) + ")" + zh_text.ID_TAIL)  # noqa: E731
                    if zh_strong or zh_weak:
                        zh_labels.append((table, column, zh_pat(zh_strong) if zh_strong else None,
                                          zh_pat(zh_weak) if zh_weak else None))
            self._labels = labels
            self._zh_labels = zh_labels
        return self._labels + (self._zh_labels if zh_text.enabled("labels") else [])

    def stated(self, text):
        """[(table, column, value)] for every exact identifier in the text, on any table of the model."""
        tokens, found, labelled = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", text)), [], {}
        for table, column, strong, weak in self._label_patterns():
            known = self.values(table, column)
            found += [(table, column, t) for t in sorted(tokens & known)
                      if re.search(r"\d", t) and re.search(r"[A-Za-z]", t)]
            for n, pattern in enumerate((strong, weak)):
                for number in (pattern.findall(text) if pattern else []):
                    if number in known:
                        (found.append((table, column, number)) if n == 0
                         else labelled.setdefault(number, []).append((table, column)))
        for number, cols in labelled.items():  # a weak label counts only when one column holds the number
            if len(cols) == 1 and not any(f[2] == number for f in found):
                found.append((*cols[0], number))
        found = list(dict.fromkeys(found))
        # one column name and value on several tables is one identifier: keep the table it is the whole key of
        owners = {(c, v) for t, c, v in found if self.single_key.get(t) == c}
        return [f for f in found if (f[1], f[2]) not in owners or self.single_key.get(f[0]) == f[1]]

    def business(self, text):
        """V2_RECORD_KEYS: [(table, key column, key value, "Table.Column=token")] for each token with a letter and a digit
        that is the value of one row of a column whose filled values all differ (an order, purchase order or account
        number), in a table with a one-column primary key. Read from the tables once; a token held twice names nothing."""
        if self._business is None:
            index = {}
            for table, key in self.single_key.items():
                path = self.dir / f"{table}.csv"
                if not path.is_file() or path.is_symlink():
                    continue
                with path.open(encoding="utf-8", newline="") as stream:
                    reader = csv.reader(stream)
                    head, rows = next(reader, []), list(reader)
                if key not in head:
                    continue
                at = head.index(key)
                for column in self.fields.get(table, ()):
                    if column == key or column not in head or (table, column) in self.parents:
                        continue
                    n = head.index(column)
                    filled = [(r[n], r[at]) for r in rows if len(r) > n and r[n]]
                    seen = dict(filled)
                    if len(seen) != len(filled):   # a value held by two rows: the column names no record
                        continue
                    for value, row_key in seen.items():
                        if re.search(r"[A-Za-z]", value) and re.search(r"\d", value):
                            index.setdefault(value, []).append((table, key, row_key, column))
            self._business = index
        tokens = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", text))
        out = [(t, k, v, f"{t}.{c}={token}") for token in sorted(tokens) if len(self._business.get(token, ())) == 1
               for t, k, v, c in self._business[token]]
        # F4: an order written as a document number, the initials of its key and the key ("SO-58904", "PO418")
        for prefix, number in re.findall(r"(?<![A-Za-z0-9-])([A-Z]{2,4})[- ]?(\d{3,})(?![A-Za-z0-9-])", text):
            owners = [(t, k) for t, k in self.single_key.items() if _initials(k) == prefix and number in self.values(t, k)]
            if len(owners) == 1:
                out.append((*owners[0], number, f"{owners[0][0]}.{owners[0][1]}={prefix}{number}"))
        return out

    def unknown(self, text):
        """V2_RECORD_KEYS: [(tables, written)] for an identifier of three or more digits written after an entity word
        (`Sales order 99999`, 销售订单 99999) that no key column of that word holds."""
        hits = {}
        for table, column, strong, _ in self._label_patterns():
            for m in strong.finditer(text) if strong else ():
                if len(m[1]) >= 3:
                    hits.setdefault((m[0].strip(), m[1]), []).append((table, column))
        return [(sorted({t for t, _ in cols}), said) for (said, number), cols in hits.items()
                if not any(number in self.values(t, c) for t, c in cols)]

    def chunk_keys(self, text):
        """The entity keys a passage and its context state, plus the owners they reach through declared
        relationships (`derived`, with the path in `note`). With V2_RECORD_KEYS also the records that a business
        identifier names (`stated`, with the identifier in `note`)."""
        out = [{"key": f"{t}.{c}={v}", "how": "stated"} for t, c, v in self.stated(text)]
        found = self.stated(text)
        if lm.on("V2_RECORD_KEYS"):
            for t, c, v, note in self.business(text):
                if f"{t}.{c}={v}" not in {k["key"] for k in out}:
                    out.append({"key": f"{t}.{c}={v}", "how": "stated", "note": note})
                    found.append((t, c, v))
        if self.foundation is not None:   # V2_FOUNDATION: the record a text names by the identity the foundation declares
            for t, c, v, note in fd.stated_keys(self.foundation, self.model, self, text):
                if f"{t}.{c}={v}" not in {k["key"] for k in out}:
                    out.append({"key": f"{t}.{c}={v}", "how": "stated", "note": note})
                    found.append((t, c, v))
        seen, queue = {k["key"] for k in out}, [(t, c, v, 1) for t, c, v in found]
        while queue:
            table, column, value, depth = queue.pop(0)
            row = self.row(table, column, value)
            for fk, parent, key in self.children.get(table, ()) if row and depth <= 2 else ():
                if fk != column and row.get(fk) in self.values(parent, key):
                    name = f"{parent}.{key}={row[fk]}"
                    if name not in seen:
                        seen.add(name)
                        out.append({"key": name, "how": "derived", "note": f"{table}.{column}={value} -> {fk}"})
                        queue.append((parent, key, row[fk], depth + 1))
        return out

    def key_value(self, table, column, texts):
        """The one existing value of a key column found as a token in the texts, else None (none or several)."""
        known = self.values(table, column)
        found = {t for text in texts for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", text)} & known
        return next(iter(found)) if len(found) == 1 else None

    def resolve(self, table, text):
        """'Table.Column=value' for each exact identifier in the text, joined by '; ', or 'unresolved'."""
        tokens, found = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", text)), []
        for column in self.keys.get(table, ()):
            known = self.values(table, column)
            mixed = {v for v in known if re.search(r"\d", v) and re.search(r"[A-Za-z]", v)}
            found += [f"{table}.{column}={t}" for t in sorted(tokens & mixed)]
            for number in re.findall(rf"(?i)\b{_spaced_name(column)}\s*[:#]?\s*(\d+)\b", text):
                if number in known:  # a bare number counts only right after its column label
                    found.append(f"{table}.{column}={number}")
        return "; ".join(dict.fromkeys(found)) or "unresolved"


# ---------------------------------------------------------------- chunk context

_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)


def chunk_context(title, chunk, artifact=None):
    """Document title, nearest preceding heading, speaker: what a reader sees around the passage."""
    parts = [f"Document: {title}"] if title else []
    if artifact:
        headings = _HEADING.findall(artifact[:chunk["start_offset"]])
        if headings:
            parts.append(f"Section: {headings[-1]}")
    if chunk.get("speaker"):
        parts.append(f"Speaker: {chunk['speaker']}")
    if chunk.get("segment"):     # only with V2_CALL_SEGMENTS
        parts.append("Segment: " + chunk["segment"].replace("_", " "))
    return "\n".join(parts)


# ---------------------------------------------------------------- build

_POOLS, _POOLS_LOCK = {}, threading.Lock()


def _pool_map(fn, *iterables):
    """`map(fn, ...)` as a list, the calls on a thread pool shared by the process: `V2_INTERPRET_WORKERS` threads
    (default 4; 1 is the plain sequential loop), so sources that run in parallel do not multiply the workers.
    Results keep their order; the first failure in order is raised, as in the loop."""
    try:
        workers = max(1, int(os.environ.get("V2_INTERPRET_WORKERS", "4")))
    except ValueError:
        workers = 4
    if workers == 1:
        return list(map(fn, *iterables))
    with _POOLS_LOCK:
        pool = _POOLS.setdefault(workers, ThreadPoolExecutor(max_workers=workers, thread_name_prefix="interpret"))
    return list(pool.map(telemetry.carry(fn), *iterables))


def interpret_items(mapper, interpreter, entity_keys, items, *, strict=False, degrade_bad_replies=False, progress=None,
                    concepts=(), batch=None, **options):
    """Decisions per item: retrieval candidates, then the interpreter's links after the guards.

    `items` are {"text", "context", "source_kind"}. Each item yields a list of one to three decisions: one per
    link, or exactly one with relation `none` (no counterpart, or degraded). `strict` re-raises provider errors
    (evaluation), except that `degrade_bad_replies`
    keeps an unusable reply as a degraded record; a missing recorded reply (`ChatMiss`) always raises.
    `options` are the candidate settings (`variant`, `pool`, `whole_max`, `extra`; see `candidate_settings`).
    `concepts` are catalog concepts; with V2_DOC_CONCEPTS the approved document-only ones are offered to every decision
    as targets beside the definitions (`concept_cards`). `batch`: the size of a batch of form fields (default `form_batch()`).
    A decision's `candidates` are the ids the deciding call saw (at most MAX_STORED); `method` names the variant
    and, for V2S, the size of the wide list and of the shortlist.
    """
    setting = candidate_settings(**options)
    variant, pool = setting["variant"], setting["pool"]
    matching = key_match.key_match_enabled()
    grouped_round2, prose, record_keys = lm.round2(), lm.on("V2_PROSE_PASS"), lm.on("V2_RECORD_KEYS")
    documents = {"check": lm.document_mode() == "check"}
    retrieval = [{**i, "anchor_kind": "native_text"} for i in items]
    restated = {}
    if variant == "expanded" and interpreter is not None and interpreter.available:
        def restate(item):  # step one: one sentence in business terms; a bad reply falls back to plain hybrid
            try:
                return interpreter.restate(item["text"], item["context"])
            except (InterpreterError, ChatError) as error:
                if strict and not (degrade_bad_replies and isinstance(error, InterpreterError)):
                    raise
                return None
        for n, text in enumerate(_pool_map(restate, items)):
            restated[n] = text
            if text:
                retrieval[n] = {**retrieval[n], "text": f"{items[n]['text']}\n{text}"}
    results = mapper.map_many(retrieval, k=VARIANTS[variant] or pool, legs=LEGS.get(variant, ("lexical", "vector"))) if items else []
    targets = concept_cards(concepts) if lm.on("V2_DOC_CONCEPTS") else {}
    cards = {**mapper.cards, **targets} if targets else mapper.cards
    batched, size = {}, batch or form_batch()   # V2_FOUNDATION (round 3b): field passages of a form whose entity is known
    asked, offered = {}, {}   # V2_LINK_FIXES (I-1): the shortlist of each item of a list, and the cards of a batch of items
    if size > 1 and _batches(interpreter):
        form = [n for n, i in enumerate(items) if _batchable(i) and not i.get("hint")]   # V2_LINK_P2: a hinted part alone

        def ask(ns):
            ids = offered.get(ns[0]) or list(dict.fromkeys(list(items[ns[0]]["offer"]) + list(targets)))
            try:
                return ns, interpreter.interpret_batch([items[n] for n in ns], [cards[i] for i in ids])
            except (InterpreterError, ChatError):   # the passages are asked one by one
                return ns, [None] * len(ns)
        groups = [g for g in (form[a:a + size] for a in range(0, len(form), size)) if len(g) > 1]
        for run in _lists(items):   # V2_LINK_FIXES (I-1): no known entity, the items of one list
            order = [[r["id"] for r in sorted(results[n]["candidates"], key=lambda r: r["retrievalRank"])] for n in run]
            if variant == "two_step":   # one shortlist call for the whole list, over the union of the candidates
                whole = len(cards) <= setting["whole_max"]
                wide = list(dict.fromkeys([i for r in order for i in (r if whole else r[:pool])] + list(cards if whole else targets)))
                try:
                    short = interpreter.shortlist("\n\n".join(items[n]["text"] for n in run), items[run[0]]["context"],
                                                  [cards[i] for i in wide])
                except (InterpreterError, ChatError):   # the items are asked one by one, as without the fix
                    continue
                if not short:   # the shared text has more values than one item: an abstention here says nothing of the items
                    continue
                asked.update(dict.fromkeys(run, short))
                ids = short + [i for r in order for i in [x for x in r if x not in short][:setting["extra"]]]
            else:
                ids = [i for r in order for i in r[:VARIANTS[variant] or K]] + list(targets)
            alone = [n for n in run if _list_item(items[n])]
            for a in range(0, len(alone), size) if ids else ():
                if len(alone[a:a + size]) > 1:
                    groups.append(alone[a:a + size])
                    offered[alone[a]] = list(dict.fromkeys(ids))
        for ns, replies in _pool_map(ask, groups):
            batched.update((n, r) for n, r in zip(ns, replies) if r is not None)

    def decide(n, item, result):
        ranked = [r["id"] for r in sorted(result["candidates"], key=lambda r: r["retrievalRank"])]
        rows = {r["id"]: r for r in result["candidates"]}
        tag = f"{variant}:{VARIANTS[variant]}"
        ids = ranked[:VARIANTS[variant] or K] + list(targets)
        notes = {"retrievalDegraded": result["degraded"], "context": item["context"], "variant": variant}
        if variant == "expanded":
            notes["restatement"] = restated.get(n)
            notes["restatePrompt"] = RESTATE_VERSION
            notes["expandedFallback"] = bool(items) and restated.get(n) is None
        spoken = item.get("source_kind") in ("audio", "video") or bool(item.get("spoken"))   # its identifiers match exactly or not
        # V2_LINK_P2 (prose): a part's hint is read by the shortlist and the decision only, never by the verification
        said_context = f"{item['context']}\n{item['hint']}" if item.get("hint") else item["context"]
        own = item.get("own_context", item["context"])   # without the document line of V2_DOC_CONTEXT: not this passage's keys
        keys = entity_keys.chunk_keys(f"{item['text']}\n{own}")
        unknown = entity_keys.unknown(item["text"]) if lm.on("V2_RECORD_KEYS") else []
        if unknown:   # a key the passage writes that is no row: no key is written, no key is inherited, the link is flagged
            notes["unknownKeys"] = sorted({t for tables, _ in unknown for t in tables})

        def base_for(ids):
            return dict(candidates=ids[:MAX_STORED], entity_key=_joined(keys), entity_keys=keys, stated_value=None,
                        unit=None, period=None, definition_id=None, canonical_definition_id=None, relation="none",
                        interpretation=None, scores={i: {"retrieval": rows[i]["retrieval"], "lexical": rows[i]["lexical"],
                                                        "proximity": rows[i]["proximity"]} for i in ids[:MAX_STORED] if i in rows})

        base = base_for(ids)
        if interpreter is None or not interpreter.available:
            if variant == "two_step":  # no model: record what step one would have offered, for offered-share measurement
                whole = len(cards) <= setting["whole_max"]
                notes["step1"] = {"offered": len(cards) if whole else min(pool, len(ranked)), "wholeCatalog": whole,
                                  "ids": [] if whole else ranked[:pool]}
            return [{**base, "method": "retrieval_only", "model_revision": None, "status": "degraded",
                         "notes": {**notes, "degraded": "no_interpreter"}}]
        # V2_INTERPRET_PROMPT=interp-v4: interp-v4 for a passage with commitment wording, interp-v3 for the others
        switched = getattr(interpreter, "version", PROMPT_VERSION) != PROMPT_VERSION
        version = interpreter.version_for(item["text"]) if switched else PROMPT_VERSION
        grouped = bool(getattr(interpreter, "groups", False))
        vtag = f"{version}+{GROUPS_VERSION}" if grouped else version
        if getattr(interpreter, "coverage", False):   # V2_VALUE_COVERAGE
            vtag += f"+{COVERAGE_VERSION}"
        method = f"interpret:{vtag}+{result['arm']}+{tag}"
        match = item.get("label_match")   # V2_LINK_VERIFY=flag, second pass of build_links: the tables of the document's links
        labelled = lm.labelled_field(item["text"], item.get("element_kind"))
        try:
            offer = item.get("offer")   # V2_FOUNDATION: the relationships of the document's entity and its neighbours
            if offer is not None:
                notes["foundation"] = item["foundation"]
            if match is not None:   # code offers the definitions the label names; no shortlist call
                ids = lm.label_match(item["text"], [i for i in ranked if offer is None or i in offer], cards, entity_keys,
                                     match, interpreter.shortlist_max)
                notes["labelMatch"] = {"offered": ids, "tables": sorted(match)}
                method = f"interpret:{vtag}+{LABEL_VERSION}+{result['arm']}+label_match>{len(ids)}"
                base = base_for(ids)
                if not ids:
                    return [{**base, "method": method, "model_revision": interpreter.model, "status": "proposed",
                             "interpretation": "No definition the label names fits this document.",
                             "notes": {**notes, "dropped": [], "withdrawn": []}}]
            elif offer is not None:   # V2_FOUNDATION, any variant: the foundation's offer is the shortlist, no shortlist call
                ids = list(dict.fromkeys([i for i in ranked if i in offer] + list(offer) + list(targets)))
                method = f"interpret:{vtag}+{result['arm']}+foundation>{len(ids)}"
                base = base_for(ids)
            elif variant == "two_step":
                whole = len(cards) <= setting["whole_max"]
                wide = list(dict.fromkeys(ranked + list(cards))) if whole else ranked[:pool] + list(targets)
                tag = f"two_step:{len(wide)}"
                method = f"interpret:{vtag}+{result['arm']}+{tag}>!"  # replaced once the shortlist is known
                step1 = {"offered": len(wide), "wholeCatalog": whole, "prompt": PROMPTS[version][2] if switched else SHORTLIST_VERSION}
                if not whole:
                    step1["ids"] = wide
                notes["step1"] = step1
                short = asked[n] if n in asked else interpreter.shortlist(item["text"], said_context, [cards[i] for i in wide])
                step1["shortlist"] = short
                ids = short + [i for i in ranked if i not in short][:setting["extra"]] if short else []
                method = f"interpret:{vtag}+{result['arm']}+{tag}>{len(short)}"
                base = base_for(ids)
                if not short:  # an empty shortlist is an abstention: no second call
                    return [{**base, "method": method, "model_revision": interpreter.model, "status": "proposed",
                                 "interpretation": "No definition of the semantic layer is about this passage.",
                                 "notes": {**notes, "dropped": [], "withdrawn": []}}]
            limit = _cap(item["text"])   # V2_LINK_P2 (cap): more than three value mentions, one link per mention
            reply = batched.get(n) or interpreter.interpret(item["text"], said_context, [cards[i] for i in ids],
                                                            **({"labelled": True} if match is not None else {}),
                                                            **({"limit": limit} if limit != MAX_LINKS else {}))
            method += f"+{BATCH_VERSION}:{size}" if n in batched else ""
        except (InterpreterError, ChatError) as error:
            if strict and not (degrade_bad_replies and isinstance(error, InterpreterError)):
                raise
            return [{**base, "method": method, "model_revision": interpreter.model, "status": "degraded",
                         "notes": {**notes, "degraded": type(error).__name__}}]
        common = {**base, "interpretation": reply["interpretation"], "method": method,
                  "model_revision": interpreter.model, "status": "proposed"}
        decisions, contradicted, removed = [], [], []   # removed: every proposal a rule withdrew, with the rule and its reason
        flagging = getattr(interpreter, "verify", "") == "flag" and labelled   # a rule flags instead of withdrawing
        for link in reply["links"]:
            ident = link["definition_id"]
            flags = [] if match is None else [{"rule": "label_match", "detail": "offered by code from the label after "
                                               "the model linked nothing; check before approving"}]
            flags += [{"rule": "record_key_not_found", "detail": f"{said} is no row of {', '.join(tables)}"}
                      for tables, said in unknown]
            guarded = apply_guards(link, item["text"], cards[ident], source_kind=item.get("source_kind"),
                                   constrained=ident in mapper.constrained)
            if guarded["definition_id"] is None:  # a guard withdrew the link
                removed.append({"definition_id": ident, "rule": f"guard:{guarded['guards'][-1]}", "detail": guarded["reason"]})
                continue
            if n in batched and "stated_value_not_in_passage" in guarded["guards"]:   # a value of another passage
                removed.append({"definition_id": ident, "rule": "batch_value_not_in_passage",
                                "detail": f"{link['stated_value']} is not written in this passage"})
                continue
            if switched:
                guarded = _identifier_guard(guarded, cards[ident], entity_keys)
            # V2_ZH_LINKING. Withdrawn in flag mode too: flagged as about links on 2026-11-25 they were 0 right and 29 wrong
            # in the six Chinese contracts (2 runs); a measure word is not about the unit-of-measure table.
            if _zh_value_not_held(guarded, cards[ident], entity_keys, item["text"]):
                removed.append({"definition_id": ident, "rule": "guard:zh_value_not_held",
                                "detail": f"{guarded['stated_value']} is no value of {cards[ident]['name']}"})
                continue
            whole_text = item.get("whole", item["text"])   # V2_LINK_P2 (prose): a part is checked on its whole passage
            if prose and _reference_only(guarded["stated_value"], whole_text):   # V2_PROSE_PASS: "Incoterms 2020", "section 4.2"
                removed.append({"definition_id": ident, "rule": "value_is_a_reference",
                                "detail": f"{guarded['stated_value']} is written only inside a reference or a name"})
                continue
            if prose and (whole := _whole_number(guarded["stated_value"], whole_text)) != guarded["stated_value"]:
                if whole is None:   # F1: written only inside several longer numbers
                    removed.append({"definition_id": ident, "rule": "value_is_part_of_a_number",
                                    "detail": f"{guarded['stated_value']} is written only inside longer numbers"})
                    continue
                guarded = {**guarded, "stated_value": whole, "guards": [*guarded["guards"], "whole_number"]}
            if record_keys and (sibling := _labelled_sibling(ident, guarded["stated_value"], item["text"], cards)):
                if any(x["definition_id"] == sibling for x in reply["links"]):   # F5: the labelled column is linked
                    removed.append({"definition_id": ident, "rule": "label_names_sibling",
                                    "detail": f"the label names {cards[sibling]['name']}, which this passage links"})
                    continue
                ident, guarded = sibling, {**guarded, "guards": [*guarded["guards"], "label_names_sibling"]}
            if ident in targets:   # a document-only concept: no table, no key column
                canonical, table, column = ident, None, None
            else:
                canonical = entity_keys.canonical_id(ident)
                table = canonical.rsplit("/", 2)[1] if cards[ident]["kind"] == "field" else cards[ident]["dataset"]
                column = canonical.rsplit("/", 1)[1]
            said = guarded["entity"] if guarded["entity"] and guarded["entity"] in item["text"] + own else ""
            matched = []  # V2_KEY_MATCH: how this link's key was attached, or why not
            if (cards[ident]["kind"] == "field" and column in entity_keys.keys.get(table, ())
                    and "allegation_is_not_a_recorded_value" not in guarded["guards"]):
                if matching:
                    raw = link["stated_value"] if _norm(link["stated_value"]) in _norm(item["text"]) else None
                    value, note = key_match.in_column(entity_keys, table, column, [guarded["stated_value"], raw, said],
                                                      [item["text"], said], exact=spoken)
                    if value is None and lm.judge_enabled() and not spoken:   # V2_KEY_JUDGE: near keys, one yes attaches
                        value, note = lm.judge(interpreter, entity_keys, table, column, note, item["text"])
                    matched.append(note)
                else:
                    value = entity_keys.key_value(table, column, [item["text"], said])
                if value is not None:  # a key field's value is the identifier the passage names
                    guarded = {**guarded, "stated_value": note["value"] if matching else value, "relation": "states_value_of",
                               "guards": [*guarded["guards"], "key_value_in_passage"]}
                    keys = keys + [{"key": f"{table}.{column}={value}", "how": "stated"}] if not any(
                        k["key"] == f"{table}.{column}={value}" for k in keys) else keys
            elif lm.on("V2_KEY_RECORDS") and (found := key_match.business_record(
                    entity_keys, cards[ident], guarded["stated_value"])):
                matched.append(found)      # an identifier that is unique in its table names its record
                keys = keys + [{"key": found["key"], "how": "stated"}] if not any(k["key"] == found["key"] for k in keys) else keys
            elif matching:  # a value linked to any other definition: only a key of one domain of the whole model
                for written in dict.fromkeys(v for v in (guarded["stated_value"], said) if v):
                    key, note = key_match.unique_domain(entity_keys, written, exact=spoken)
                    matched += [note] if note else []
                    keys = keys + [{"key": key, "how": "stated"}] if key and not any(k["key"] == key for k in keys) else keys
            extra = {}
            if grouped_round2:   # A5: a key on a link of another definition; A6: an identity key is never code's decision
                attached = [m["key"] for m in matched if m["step"] == "unique_domain"]
                if attached:
                    extra["definitionReview"] = {"reason": "the value is a key and the definition is not a key definition",
                                                 "key": attached[0]}
                homes = [c for c in (cards.get(canonical), *(cards.get(_key_definition(canonical, k)) for k in attached)) if c]
                if lm.identity_restricted(cards[ident]) or any(lm.identity_restricted(c) for c in homes):
                    extra["identityReview"] = "the definition asks for a reviewed identity decision"
            if (documents.get("check") or record_keys) and table and not lm.fits_document(
                    entity_keys, table, item.get("records", ())):   # V2_DOC_CONTEXT=check, or F2 with V2_RECORD_KEYS
                contradicted.append(ident)   # another business side than the document's own records
                removed.append({"definition_id": ident, "rule": "document_context",
                                "detail": f"{table} is not on the business side of the document's records"})
                continue
            if getattr(interpreter, "verify", "") and n in batched:   # checked with its batch (`_verify_batched`)
                extra["verify"] = "pending"
            elif getattr(interpreter, "verify", ""):
                why = []
                answer = lm.verify_link(interpreter, item["text"], item["context"], cards[ident], guarded, why)
                extra["verify"] = answer
                kept = interpreter.verify == "flag" and _kept_on_no(item, ident, guarded, reply["links"])   # V2_LINK_P2
                if answer == "no" and (flagging or kept):
                    flags.append({"rule": "verify", "answer": answer, "detail": why[0] if why else ""})
                elif answer == "no" and interpreter.verify in ("drop", "flag"):
                    removed.append({"definition_id": ident, "rule": "verify", "detail": f"{answer}: {why[0] if why else ''}"})
                    continue
            decisions.append({**common, "definition_id": ident, "canonical_definition_id": canonical,
                              "relation": guarded["relation"], "stated_value": guarded["stated_value"],
                              "unit": guarded["unit"], "period": guarded["period"], "entity_keys": keys, "entity_key": _joined(keys),
                              "notes": {**notes, "guards": guarded["guards"], "reason": guarded["reason"],
                                        "dropped": reply["dropped"],
                                        **extra, **({"withdrawn": removed} if removed else {}),
                                        **({"flag": flags} if flags else {}),
                                        **({"modelGroup": link.get("group"), "modelRole": link.get("role")}
                                           if grouped else {}), **({"keyMatch": matched} if matched else {})}})
        return decisions or [{**common, "notes": {**notes, "dropped": reply["dropped"],
                                                       "withdrawn": removed}}]
    if progress is None:
        decided = _pool_map(decide, range(len(items)), items, results)
    else:
        finished, lock = 0, threading.Lock()

        def counted(*args):
            nonlocal finished
            out = decide(*args)
            with lock:
                finished += 1
                progress(finished, len(items))
            return out
        progress(0, len(items))
        decided = _pool_map(counted, range(len(items)), items, results)
    if batched and getattr(interpreter, "verify", ""):
        decided = _verify_batched(interpreter, items, decided, groups, cards)
    return decided


def _kept_on_no(item, ident, link, others):
    """V2_LINK_P2 (verify), flag mode: a verification no keeps the link, flagged, when the foundation offered the field,
    the stated value is written in the passage and no other link of the passage claims that value."""
    value = link.get("stated_value")
    return lm.p2("verify") and ident in (item.get("offer") or ()) and bool(value) and _in_passage(value, item["text"]) \
        and not any(o.get("definition_id") != ident and _same(o.get("stated_value") or "", value) for o in others)


def _batches(interpreter):
    """V2_FOUNDATION (round 3b): form fields are batched only with one plain deciding call per passage."""
    return interpreter is not None and interpreter.available and not getattr(interpreter, "groups", False) \
        and getattr(interpreter, "agree", 1) == 1


def _list_item(item):
    """V2_LINK_FIXES (1a): a text passage with exactly one list item line, as `chunk_index._list_units` cuts a list (a
    lead-in may share the passage of the first item), and no change wording. With V2_AMENDMENTS, which cuts the list."""
    return lm.on("V2_LINK_FIXES") and lm.on("V2_AMENDMENTS") and item.get("element_kind") in (None, "text") \
        and sum(bool(_LIST_ITEM.match(line)) for line in item["text"].split("\n")) == 1 and not _CHANGE.search(item["text"])


def _lists(items):
    """V2_LINK_FIXES (I-1): runs (two or more neighbours) of list items whose document entity is not known and that are
    not asked by label: the items of one list. A list item here may carry change wording. V2_LINK_P2 (prose): a part
    with a hint is asked alone, so that its shortlist and decision read the hint."""
    if not (lm.on("V2_LINK_FIXES") and lm.on("V2_AMENDMENTS")):
        return []
    runs, run = [], []
    for n, item in enumerate(items):
        if item.get("offer") is None and item.get("label_match") is None and item.get("element_kind") in (None, "text") \
                and not item.get("hint") and sum(bool(_LIST_ITEM.match(line)) for line in item["text"].split("\n")) == 1:
            run.append(n)
        else:
            runs, run = [*runs, run], []
    return [r for r in [*runs, run] if len(r) > 1]


def _batchable(item):
    """A field passage of a form whose entity is known, not asked by label, and no change row (asked alone).
    V2_LINK_FIXES (1a): also a list item (`_list_item`), so that the items of a list are decided in the calls of the
    fields and a list cut into its items costs no call more."""
    if item.get("offer") is None or item.get("label_match") is not None:
        return False
    if item.get("element_kind") == "field":
        return not _CHANGE.search(item["text"])
    return _list_item(item)


def _verify_batched(interpreter, items, decided, groups, cards):
    """V2_FOUNDATION (round 3b): the links of one batch of form fields are verified in one call (`lm.verify_links`),
    each claim on its own passage; an answer is applied as `decide` applies the answer for one link (flag, or withdraw)."""
    decided = [[{**d, "notes": dict(d["notes"])} for d in ds] for ds in decided]
    todo = [[(n, d) for n in ns for d in decided[n] if d["notes"].get("verify") == "pending"] for ns in groups]
    gone = []
    for found, answers in zip(todo, _pool_map(lambda found: lm.verify_links(interpreter, [
            (items[n]["text"], items[n]["context"], cards[d["definition_id"]], d) for n, d in found]) if found else [], todo)):
        for (n, d), (answer, why) in zip(found, answers):
            d["notes"]["verify"] = answer
            kept = lm.labelled_field(items[n]["text"], items[n].get("element_kind")) \
                or _kept_on_no(items[n], d["definition_id"], d, decided[n])   # V2_LINK_P2 (verify)
            if answer == "no" and interpreter.verify == "flag" and kept:
                d["notes"]["flag"] = [*d["notes"].get("flag", []), {"rule": "verify", "answer": answer, "detail": why}]
            elif answer == "no" and interpreter.verify in ("drop", "flag"):
                gone.append((n, d, {"definition_id": d["definition_id"], "rule": "verify", "detail": f"{answer}: {why}"}))
    for n, d, removed in gone:
        rest = [x for x in decided[n] if x is not d]
        decided[n] = rest or [{**d, "definition_id": None, "canonical_definition_id": None, "relation": "none",
                               "stated_value": None, "unit": None, "period": None,
                               "notes": {**d["notes"], "withdrawn": [*d["notes"].get("withdrawn", []), removed]}}]
    return decided


def concept_cards(concepts):
    """V2_DOC_CONCEPTS (A5): a card per approved (`corrected`) catalog concept that no definition records (no exactMatch
    or closeMatch link that is not rejected), in the shape of a definition card. A proposed concept is never a target."""
    out = {}
    for c in concepts or ():
        if c.get("status") != "corrected" or any(k.get("predicate") in ("exactMatch", "closeMatch")
                                                 and k.get("status") != "rejected" for k in c.get("links") or ()):
            continue
        also = ", ".join(c.get("synonyms") or ())
        out[c["id"]] = {"id": c["id"], "kind": "concept", "name": c["id"], "label": c["label"], "unit": c.get("unit"),
                        "description": c.get("definition") or "", "role": None, "dataset": None, "datatype": None,
                        "context": f"{c['label']} (document concept). {c.get('definition') or ''}"
                                   + (f" Unit: {c['unit']}." if c.get("unit") else "") + (f" Also called: {also}." if also else "")}
    return out


def _label_pass(mapper, interpreter, entity_keys, items, decided, strict, options):
    """V2_LINK_VERIFY=flag (T2.3). A labelled field the model left without a link names its concept but not its business
    side (a quantity of a sales or of a purchase order line), so the shortlist abstains. The document's other links name
    the side: such a passage is asked once more over the definitions its label names whose table fits the tables of
    those links (`lm.label_match`), with their labels in the context. A link found this way is flagged for review.
    A document with no unflagged link gets no second call."""
    cards = mapper.cards
    linked = [d["definition_id"] for ds in decided for d in ds   # a document-only concept (V2_DOC_CONCEPTS) names no table
              if d["definition_id"] in cards and d["status"] == "proposed" and not d["notes"].get("flag")]
    tables = {cards[i]["dataset"] for i in linked if cards[i].get("dataset")}
    if not tables:
        return decided
    line = "Definitions linked from other passages of this document: " + "; ".join(
        list(dict.fromkeys(cards[i]["label"] for i in linked))[:8])
    again = [n for n, (item, ds) in enumerate(zip(items, decided))
             if lm.labelled_field(item["text"], item.get("element_kind")) and ds[0]["status"] == "proposed"
             and not item.get("past_limit")
             and not any(d["definition_id"] for d in ds)]
    asked = [{**items[n], "context": f"{items[n]['context']}\n{line}", "label_match": tables} for n in again]
    decided = list(decided)
    for n, ds in zip(again, interpret_items(mapper, interpreter, entity_keys, asked, strict=strict, **options)):
        decided[n] = ds if any(d["definition_id"] for d in ds) else [
            {**d, "notes": {**d["notes"], "labelMatch": ds[0]["notes"].get("labelMatch")}} for d in decided[n]]
    return decided


# V2_PROSE_PASS (A4): a number inside a clause reference, an identifier or a name is no value ("第595条", "section 4.2",
# "Sport-100", "Incoterms 2020"); a numbered clause's own number ("3. Delivery") is none either.
_REFERENCE = re.compile(r"第[一二三四五六七八九十百零\d.]+[条项款]|(?i:\b(?:clause|section|article)\s+\d+(?:\.\d+)*)|"
                        r"[A-Za-z]+-?\d[\w-]*|\b[A-Z][a-z]+\s(?:19|20)\d{2}\b(?![.,]\d)|\d{4}\s*年?版|(?m:^\s*#*\s*\d{1,2}\.(?=\s))")


def _reference_only(value, passage):
    """Every place the passage writes this value lies wholly inside a reference or a name that is more than the value."""
    if not value or not re.search(r"\d", value):
        return False
    places = [m.start() for m in re.finditer(rf"(?<![\d.]){re.escape(value)}(?![\d]|\.\d)", passage)]
    inside = [(m.start(), m.end()) for m in _REFERENCE.finditer(passage) if m[0].strip() != value]
    return bool(places) and all(any(a <= p and p + len(value) <= b for a, b in inside) for p in places)


def _values(text):
    return _VALUE_RE.findall(_REFERENCE.sub(" ", text))


# V2_LINK_P2 (prose, cap): a name the text sets apart: bold or quoted; or the value after a label word and a colon
_SET_APART = re.compile(r"\*\*([^*\n]{1,80}?)\*\*|[\"“「『«]([^\"”」』»\n]{1,80})[\"”」』»]")
_AFTER_LABEL = re.compile(r"(?m)(?:^|(?<=[.;。；]\s))[^\W\d_][^\n:：.;。；]{0,30}[:：]\s*([A-Z㐀-鿿][^\n,;:，；。：]{0,60}?)"
                          r"(?=\s*$|[,;，；。]|\.(?:\s|$))")


def _mentions(text):
    """V2_LINK_P2: the value mentions of a text, in order and each once: numbers and dates (`_values`), letter-digit
    codes, and names the text sets apart (`_SET_APART`, `_AFTER_LABEL`). A number or code inside such a name is the name."""
    names = [(m[1] or m[2]).strip() for m in _SET_APART.finditer(text)]
    names += [m[1].strip() for m in _AFTER_LABEL.finditer(text.replace("**", ""))]
    names = [n for n in dict.fromkeys(names) if n and not n.endswith((":", "："))]
    found = [*_values(text), *_IDENT.findall(text), *names]
    inside = lambda m: any(m != n and re.search(rf"(?<![\w.,]){re.escape(m)}(?![\w]|[.,]\d)", n) for n in names)   # noqa: E731
    return [m for m in dict.fromkeys(found) if not inside(m)]


def _cap(text):
    """V2_LINK_P2 (cap): the links one reply may hold, one per value mention when code counts more than MAX_LINKS,
    at most MAX_CAP; else MAX_LINKS."""
    count = len(_mentions(text)) if lm.p2("cap") else 0
    return min(MAX_CAP, count) if count > MAX_LINKS else MAX_LINKS


def _whole_number(value, passage):
    """V2_PROSE_PASS (F1): a number the passage writes only inside one longer number ("28" of "28,794.15", "2.5" of
    "2.5万") becomes that number; inside several, None; any other value is returned unchanged."""
    v = (value or "").strip()
    if not re.fullmatch(r"\d+(?:[.,]\d+)?", v):
        return value
    numbers = [n for n in _VALUE_RE.findall(passage) if not re.search(r"年|-", n)]
    if any(_norm(n) == _norm(v) for n in numbers):
        return value
    longer = {n for n in numbers if (n.startswith(v) and n[len(v)] in ", .\u00a0\u202f万亿")
              or (n.endswith(v) and n[-len(v) - 1] in ", .\u00a0\u202f")}
    return longer.pop() if len(longer) == 1 else (None if longer else value)


def _label_before(passage, value):
    """The words just before the first place the passage writes the value, back to the previous number or sentence."""
    return re.split(r"[。；;！？!?\n]|[，,](?!\d)|\d", passage[:passage.find(value)])[-1]


def _labelled_sibling(ident, value, passage, cards):
    """V2_RECORD_KEYS (F5): the one other measure of the same table whose label the words before the value name, when
    they name nothing that only the linked column's label has ("subtotal" names SubTotal, not TotalDue); else None."""
    card = cards.get(ident) or {}
    if card.get("kind") != "field" or card.get("role") != "measure" or not value or value not in passage:
        return None
    label = _label_before(passage, value)
    words, own = lm._words(f"{zh_text.gloss(label)} {label}"), lm._words(card["label"])
    named = [i for i, c in cards.items() if i != ident and c.get("kind") == "field" and c.get("role") == "measure"
             and c.get("dataset") == card["dataset"] and (lm._words(c["label"]) - own)
             and lm._words(c["label"]) - own <= words and not (own - lm._words(c["label"])) & words]
    return named[0] if len(named) == 1 else None


def _value_parts(text, found=_values, lines=False):
    """The parts of a prose passage that state values: its sentences, and a sentence with more values than one reply
    may link cut at its commas. A part without a value joins the next one (the last joins the one before).
    V2_LINK_P2 (prose): `found` counts the values (`_mentions`), and with `lines` a line end also ends a part."""
    parts = []
    for line in text.split("\n") if lines else [text]:
        for sentence in re.split(r"(?<=[。；;！？!?])|(?<=[A-Za-z0-9)*\"”]\.)\s+(?=[A-Z])" if lines else
                                 r"(?<=[。；;！？!?])|(?<=[a-z0-9)]\.)\s+(?=[A-Z])", line):   # P2: also after bold, a quote or a capital
            pieces = re.split(r"(?<=[，,])(?!(?<=\d[，,])\d)\s*", sentence) if len(found(sentence)) > MAX_LINKS else [sentence]
            parts += [p for p in pieces if p.strip()]
    out, carry = [], ""
    for part in parts:
        if found(part):
            out.append(carry + part)
            carry = ""
        else:
            carry += part + ("" if zh_text.has_cjk(part) else " ")
    if carry and out:
        out[-1] += ("" if zh_text.has_cjk(carry) else " ") + carry
    return [p.strip() for p in out]


def _held(mention, records):
    """V2_LINK_P2 (prose): a link of the records states this mention (the same value, or one holds the other)."""
    m = _norm(zh_text.normalise(mention))
    for r in records:
        v = _norm(zh_text.normalise(r["stated_value"])) if r["definition_id"] and r["stated_value"] else ""
        if v and (v == m or min(len(v), len(m)) > 2 and (v in m or m in v)):
            return True
    return False


def _prose_pass(mapper, interpreter, entity_keys, items, decided, strict, options):
    """V2_PROSE_PASS (A4). A prose passage whose decision left some of its values unlinked (one reply holds at most three
    links, one link per definition) is asked again part by part (`_value_parts`), with the same context. A part's link
    that states a value no link of the passage holds is added to the passage, which it still cites whole; a second value
    of one definition gets its own record. Code checks run on every part as on any passage.
    V2_LINK_P2 (prose), in place of the above. A passage with a value mention (`_mentions`) that no link of its decision
    holds, whatever the cap, is cut at sentences and line ends too (one part: the passage, whose decision is round 0);
    only its parts with such a mention are asked. A part with mentions no link holds is asked again with them named
    in a hint (`item["hint"]`, read by the shortlist and decision, not by the verification), at most 2 more rounds; a round that adds no link ends the part. Each part's decision
    (mentions linked, declined, the rules that withdrew a link) is in `notes.proseParts` of every record of the passage."""
    again, asked, rounds = [], [], {}
    for n, (item, ds) in enumerate(zip(items, decided)):
        if lm.labelled_field(item["text"], item.get("element_kind")) or item.get("element_kind") in ("table", "field") \
                or ds[0]["status"] != "proposed":
            continue
        if lm.p2("prose"):   # whatever the cap: only a passage, and only its parts, with a mention no link holds
            if [m for m in _mentions(item["text"]) if not _held(m, ds)]:
                parts = _value_parts(item["text"], _mentions, lines=True)
                rounds[n] = [{"part": part, "rounds": 0, "added": True, "withdrawn": []} for part in parts]
                left = [r for r in rounds[n] if [m for m in _mentions(r["part"]) if not _held(m, ds)]]
                if len(parts) > 1:
                    again += [(n, r) for r in left]
                    asked += [{**item, "text": r["part"], "whole": item["text"]} for r in left]
            continue
        parts = _value_parts(item["text"])
        held = {_norm(zh_text.normalise(d["stated_value"])) for d in ds if d["definition_id"] and d["stated_value"]}
        if len(parts) > 1 and {_norm(zh_text.normalise(v)) for v in _values(item["text"])} - held:
            again += [(n, None)] * len(parts)
            asked += [{**item, "text": part} for part in parts]
    decided = [list(ds) for ds in decided]

    def add(n, part, ds):
        added = False
        for d in ds:
            have = [x for x in decided[n] if x["definition_id"]]
            if not d["definition_id"] or not d["stated_value"] or any(
                    _norm(zh_text.normalise(x["stated_value"] or "")) == _norm(zh_text.normalise(d["stated_value"])) for x in have):
                continue
            extra = {}
            if any(x["definition_id"] == d["definition_id"] for x in have):
                table = _group_table(d)
                extra["record_group"] = f"{table}#{1 + sum(x['definition_id'] == d['definition_id'] for x in have)}"
            decided[n] = [*have, {**d, **extra, "notes": {**d["notes"], "prosePart": part}}]
            added = True
        return added

    def withdrawn(r, ds):
        r["withdrawn"] += [w for w in ({"definition_id": w["definition_id"], "rule": w["rule"]}
                                       for d in ds for w in d["notes"].get("withdrawn", ())) if w not in r["withdrawn"]]

    def ask(todo):   # [(n, part record or None, its asked item)]: one decision per part, as on any passage
        for (n, r, part), ds in zip(todo, interpret_items(mapper, interpreter, entity_keys, [i for *_, i in todo],
                                                          strict=strict, **options) if todo else ()):
            added = add(n, part["text"], ds)
            if r is not None:
                r["added"] = added
                withdrawn(r, ds)
    for n, records in rounds.items():   # one part: the passage's own decision is its round 0
        withdrawn(records[0], decided[n]) if len(records) == 1 else None
    ask([(n, r, part) for (n, r), part in zip(again, asked)])
    for step in (1, 2):   # V2_LINK_P2 (prose): the mentions no link holds yet, named in the context
        todo = []
        for n, records in rounds.items():
            for r in records:
                left = [m for m in _mentions(r["part"]) if not _held(m, decided[n])]
                if left and r["rounds"] == step - 1 and (step == 1 or r["added"]):
                    r["rounds"] = step
                    hint = (f"Values of this part that no link holds yet: {'; '.join(left)}. Link each one that a "
                            "candidate records; leave out one that no candidate records.")
                    todo.append((n, r, {**items[n], "text": r["part"], "whole": items[n]["text"], "hint": hint}))
        ask(todo)
    for n, records in rounds.items():
        notes = [{"part": r["part"], "linked": [m for m in _mentions(r["part"]) if _held(m, decided[n])],
                  "declined": [m for m in _mentions(r["part"]) if not _held(m, decided[n])], "rounds": r["rounds"],
                  **({"withdrawn": r["withdrawn"]} if r["withdrawn"] else {})} for r in records]
        decided[n] = [{**d, "notes": {**d["notes"], "proseParts": notes}} for d in decided[n]]
    return decided


def _zh_value_not_held(link, card, entity_keys, passage):
    """V2_ZH_LINKING, Chinese passages only: a text value stated for a text column of a table (a name, a code, a
    category) must be a value that column holds; a Chinese word such as a measure word or a party that is not in the
    data is no value of it. Numbers and dates are not checked: a contract may differ from the table."""
    value = link.get("stated_value")
    if not (zh_text.enabled("held") and zh_text.has_cjk(passage) and value and card.get("kind") == "field"
            and card.get("datatype") == "String" and card.get("role") in ("dimension", "attribute", "identifier")):
        return False
    known = entity_keys.values(card["dataset"], card["name"])
    return bool(known) and value.strip().lower() not in {k.lower() for k in known}


def _identifier_guard(link, card, entity_keys):
    """interp-v4 only: an identifier field keeps a stated value only when it is a value its column holds and no
    unit comes with it. A promised quantity ("71 units") is never the value of a product number."""
    value = link["stated_value"]
    if card.get("role") != "identifier" or card.get("kind") != "field" or value is None:
        return link
    if not link["unit"] and value in entity_keys.values(card["dataset"], card["name"]):
        return link
    return {**link, "stated_value": None, "unit": None, "period": None, "relation": "is_about",
            "guards": [*link["guards"], "identifier_value_not_held"]}


def _key_definition(sibling, key):
    """The field id of an attached key `Table.Column=value`, in the model of another definition id."""
    table, column = key.split("=", 1)[0].rsplit(".", 1)
    return f"{sibling.split('/field/', 1)[0]}/field/{table}/{column}"


def _joined(keys):
    return "; ".join(k["key"] for k in keys) or "unresolved"


def _inherit(records, entity_keys_obj):
    """Per source: when the document states exactly one key for a table, chunks with no key of that table inherit it."""
    by_chunk = {}
    for r in records:
        by_chunk.setdefault((r["source_id"], r["chunk_id"]), []).append(r)
    by_source = {}
    for (source, _), group in by_chunk.items():
        by_source.setdefault(source, []).append(group)
    for groups in by_source.values():
        subjects = {}
        for group in groups:
            for k in group[0]["entity_keys"]:
                if k["how"] == "stated":
                    subjects.setdefault(k["key"].split(".", 1)[0], set()).add(k["key"])
        for table, found in subjects.items():
            if len(found) != 1:
                continue
            (key,) = found
            for group in groups:
                if not any(k["key"].split(".", 1)[0] == table for k in group[0]["entity_keys"]) \
                        and table not in (group[0].get("notes") or {}).get("unknownKeys", ()):
                    keys = [*group[0]["entity_keys"], {"key": key, "how": "inherited",
                                                       "note": "the one key this document states for " + table}]
                    for r in group:
                        r["entity_keys"], r["entity_key"] = keys, _joined(keys)
    return records


def _inherit_entity(records, entity_keys_obj, foundation, entity):
    """V2_FOUNDATION (round 3b), after `_inherit`, for a document whose entity is known. A link on a field of the
    entity's own table, or of a table a declared relationship joins directly to it (a line of the order), that carries
    no key of that table inherits the key the document states first for it (its header); the document may name other
    records of that table, which keep their own stated keys. An inherited key reaches only a link on the key's own
    table or on a table joined directly to it: never an unrelated entity. Only a stated key is used: a real row."""
    home = foundation.home(entity, entity_keys_obj.model)
    first = next((k["key"] for r in records for k in r["entity_keys"]
                  if k["how"] == "stated" and k["key"].split(".", 1)[0] == home), None)
    joined = {}   # table -> the tables it reaches by one declared relationship, and itself
    for (child, _), (parent, _) in entity_keys_obj.parents.items():
        joined.setdefault(child, {child}).add(parent)
    named = {}    # round 3c: table -> the record the stated row of the entity names (its vendor, its product)
    for k in (k for r in records for k in r["entity_keys"] if first and k["how"] == "derived"):
        if (k.get("note") or "").startswith(first + " -> "):
            named.setdefault(k["key"].split(".", 1)[0], k["key"])
    for r in records:
        ident = r.get("definition_id") or ""
        if "/field/" not in ident:
            continue
        table = ident.rsplit("/", 2)[1]
        near = joined.get(table, {table})
        keys = [k for k in r["entity_keys"] if k["how"] != "inherited" or k["key"].split(".", 1)[0] in near]
        if first and home in near and not any(k["key"].split(".", 1)[0] == home for k in keys) \
                and home not in (r.get("notes") or {}).get("unknownKeys", ()):
            keys = [*keys, {"key": first, "how": "inherited", "note": f"the key the document states for its {entity}"}]
        if table in named and not any(k["key"].split(".", 1)[0] == table for k in keys):
            keys = [*keys, {"key": named[table], "how": "inherited", "note": f"the record {first} names"}]
        r["entity_keys"], r["entity_key"] = keys, _joined(keys)
    return records


def _composite_keys(links, entity_keys_obj):
    """V2_LINK_FIXES (K1). A link on a field of a table whose primary key has several columns, each a foreign key (an
    association table: a product and its vendor), that carries exactly one key of each parent gets the key of its own
    row: one key per key column, in primary-key order. Only when that row is in the data."""
    primary = {d["name"]: d.get("primary_key") or [] for d in entity_keys_obj.model.get("datasets", [])}
    for r in links:
        ident = r.get("definition_id") or ""
        table = ident.rsplit("/", 2)[1] if "/field/" in ident else None
        columns = primary.get(table) or []
        if len(columns) < 2 or not all((table, c) in entity_keys_obj.parents for c in columns):
            continue
        have = [k["key"] for k in r["entity_keys"]]
        said = [{k.split("=", 1)[1] for k in have if k.startswith("{}.{}=".format(*entity_keys_obj._canon(table, c)))}
                for c in columns]
        if any(len(v) != 1 for v in said):
            continue
        values = [v.pop() for v in said]
        if not any(all(row.get(c) == v for c, v in zip(columns, values)) for row in entity_keys_obj.rows(table)):
            continue
        r["entity_keys"] = [*r["entity_keys"], *({"key": f"{table}.{c}={v}", "how": "derived",
                                                  "note": f"the row of {table} that the keys of its parents name"}
                                                 for c, v in zip(columns, values) if f"{table}.{c}={v}" not in have)]
        r["entity_key"] = _joined(r["entity_keys"])
    return links


_ROW_HEAD = re.compile(r"^## (?:.+ · )?(?:Row \d+|第\d+行): ")   # the heading the chunker writes before a table row's cells


def _agrees(held, said):
    """V2_LINK_P2 (linekeys): a value of the data and a stated value are one: the same text, number or date."""
    held, said = (held or "").strip(), zh_text.normalise((said or "").strip())
    if not held or not said:
        return False
    if held.lower() == said.lower():
        return True
    if all(re.fullmatch(r"\d[\d,]*(?:\.\d+)?", v) for v in (held, said)):
        return fd.Decimal(held.replace(",", "")) == fd.Decimal(said.replace(",", ""))
    return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", said)) and held[:10] == said


def _line_keys(links, entity_keys_obj):
    """V2_LINK_P2 (linekeys), after the document key is set. The cells of one table row (the row heading of the chunker,
    then its cell passages) whose links sit on a child table of a keyed record (an order line, a purchase line, a
    routing step: a primary key of several columns, one a foreign key to that record) are matched against the child
    rows of that record in the data. Each cell states a value: of the child row itself (quantity, price, dates, cost),
    or of a record the child row refers to (the product, by its key or by a value only one of its rows holds). A value
    that a change replaced matches by its old value too. When exactly one child row agrees with every stated value,
    its full primary key, in primary-key order, is written on every link of the table row, noted as looked up. A tie,
    no agreeing row, a row with no stated value, or no keyed record: no key."""
    primary = {d["name"]: d.get("primary_key") or [] for d in entity_keys_obj.model.get("datasets", [])}
    rows, row = [], None
    for r in links:
        text = r["span"]["text"].strip()
        if _ROW_HEAD.match(text):
            row = []
            rows.append(row)
        elif row is not None and lm.labelled_field(text, "field"):
            row.append(r)
        else:
            row = None
    for row in rows:
        named = [r for r in row if "/field/" in (r.get("definition_id") or "")]
        for child in dict.fromkeys(r["definition_id"].rsplit("/", 2)[1] for r in named):
            columns = primary.get(child) or []
            refers = {c: entity_keys_obj._canon(child, c) for c in entity_keys_obj.fields.get(child, ())
                      if (child, c) in entity_keys_obj.parents}
            owner = [c for c in columns if c in refers]
            if len(columns) < 2 or not owner or len(owner) == len(columns):   # no line table (K1: an association table)
                continue
            said = {}   # child column -> the values the row states for it
            for c, (table, key) in refers.items():
                found = {k["key"].split("=", 1)[1] for r in named for k in r["entity_keys"] if k["key"].startswith(f"{table}.{key}=")}
                if c not in owner and not found:   # a record named by a value only one of its rows holds (a product name)
                    for r in named:
                        home, column = r["definition_id"].rsplit("/", 2)[1:]
                        hits = {x.get(key) for x in entity_keys_obj.rows(table)
                                if _agrees(x.get(column), r.get("stated_value"))} if home == table else set()
                        found |= hits if len(hits) == 1 else set()
                if len(found) == 1:
                    said[c] = found
                elif c in owner:   # the keyed record is not known, or not one
                    break
            else:
                for r in named:   # the cells of the child row itself; a changed value also by its old value
                    column = r["definition_id"].rsplit("/", 1)[1]
                    if r["definition_id"].rsplit("/", 2)[1] == child and r.get("stated_value") and column not in owner:
                        old = (r["notes"].get("amendment") or {}).get("old")
                        said.setdefault(column, set()).update(v for v in (r["stated_value"], old) if v)
            if not all(c in said for c in owner) or not set(said) - set(owner):
                continue
            agree = [x for x in entity_keys_obj.rows(child)
                     if all(any(_agrees(x.get(c), v) for v in values) for c, values in said.items())]
            if len(agree) != 1:
                continue
            note = (f"looked up: the one row of {child} under " + ", ".join(f"{c}={next(iter(said[c]))}" for c in owner)
                    + " that agrees with " + ", ".join(c for c in said if c not in owner))
            for r in named:
                have = {k["key"] for k in r["entity_keys"]}
                add = [{"key": f"{child}.{c}={agree[0][c]}", "how": "derived", "note": note} for c in columns
                       if f"{child}.{c}={agree[0][c]}" not in have]
                if add:
                    r["entity_keys"] = [*r["entity_keys"], *add]
                    r["entity_key"] = _joined(r["entity_keys"])
    return links


def _record(chunk, decision):
    return {"chunk_id": chunk["chunk_id"], "source_id": chunk["source_id"], "source_revision": chunk["source_revision"],
            "span": {"start": chunk["start_offset"], "end": chunk["end_offset"], "page": chunk["page"],
                     "text": chunk["text"]}, "actor": "pipeline", **decision}


_GIVEN = object()


def build_links(workspace, chunks, mapper, interpreter, entity_keys, *, title=None, source_kind=None,
                artifact=None, strict=False, limit=None, progress=None, earlier=None, concepts=(), foundation=_GIVEN,
                **options):
    """Links of one source: every chunk has a record. The first `limit` chunks are interpreted (default
    `max_linked_chunks()`); each later chunk gets one `not_processed` record. `earlier` are stored links of other
    sources; only V2_AMENDMENTS reads them (the clause an amendment replaces). `concepts`: see `interpret_items`.
    `foundation`: the given Ossie foundation (V2_FOUNDATION; by default read from the dataset's pack folder, None when the
    switch is off or the files are missing, and then everything runs as round 2). With it, the document's entity is
    resolved first (`foundation.document_entity`) and every passage is offered the relationships of that entity and its
    neighbours; the foundation's keys, rules and single-valued relationships are checked after the links are made."""
    foundation = fd.load(workspace["id"]) if foundation is _GIVEN else foundation
    entity_keys.foundation = foundation
    options = {**options, "concepts": concepts} if concepts else options
    limit = max_linked_chunks() if limit is None else limit
    done, rest = chunks[:limit], chunks[limit:]
    heading = set()
    if field_passages_enabled():  # a chunk of section headings only (a label-and-value layout makes them) needs no call
        heading = {c["chunk_id"] for c in done if all(_HEADING.fullmatch(x) for x in c["text"].split("\n") if x.strip())}
    asked = [c for c in done if c["chunk_id"] not in heading]

    def item_of(c):
        return {"text": c["text"][:2000], "context": chunk_context(title, c, artifact), "source_kind": source_kind,
                "spoken": c.get("start_seconds") is not None, "element_kind": c.get("element_kind")}
    items = [item_of(c) for c in asked]
    # Round 3f (OF-43): field passages past the limit of a form whose fields are batched (`_batches`, `_batchable`) are
    # linked too, in larger batches, so the deciding calls stay those of the fields within the limit. A batch grows to
    # at most twice its size; fields beyond that stay not processed. They get the foundation's offer with the others
    # and the document line before any decision; the label pass does not ask them again (no call more than the limit).
    later = [c for c in rest if c.get("element_kind") == "field"] if foundation is not None and form_batch() > 1 \
        and _batches(interpreter) and candidate_settings(options.get("variant"))["variant"] != "expanded" else []
    extra = [{**item_of(c), "past_limit": True} for c in later]
    header = fd.header_keys(foundation, entity_keys.model, entity_keys, "\n".join(c["text"][:2000] for c in done)) \
        if foundation is not None and lm.on("V2_RECORD_KEYS") else []   # round 3d: the record key from the data
    entity = _offer(foundation, mapper, interpreter, entity_keys, done, title, items + extra, header) \
        if foundation is not None else None
    fields, batch = sum(map(_batchable, items)), None
    if entity and fields and extra:
        calls = -(-fields // form_batch())
        kept = [(c, i) for c, i in zip(later, extra) if _batchable(i)][:calls * 2 * form_batch() - fields]
        if kept:
            batch = -(-(fields + len(kept)) // calls)
            items += [i for _, i in kept]
            ids = {c["chunk_id"] for c, _ in kept}
            done, rest = done + [c for c, _ in kept], [c for c in rest if c["chunk_id"] not in ids]
    if lm.document_mode():
        lm.add_document(items, entity_keys)
    if lm.on("V2_RECORD_KEYS"):   # F2: the records the document states (a key or a business number) set its business side
        stated = {k["key"].split(".", 1)[0] for c in done
                  for k in entity_keys.chunk_keys(f"{c['text'][:2000]}\n{chunk_context(title, c, artifact)}") if k["how"] == "stated"}
        stated |= {t for t, _, _, _ in header}
        for item in items:
            item["records"] = set(item.get("records", ())) | stated
    decided = interpret_items(mapper, interpreter, entity_keys, items, strict=strict, progress=progress, batch=batch,
                              **options)
    if getattr(interpreter, "verify", "") == "flag":
        decided = _label_pass(mapper, interpreter, entity_keys, items, decided, strict, options)
    if lm.on("V2_PROSE_PASS"):
        decided = _prose_pass(mapper, interpreter, entity_keys, items, decided, strict, options)
    decided = iter(decided)
    only_heading = dict(candidates=[], scores={}, stated_value=None, unit=None, period=None, definition_id=None,
                        canonical_definition_id=None, relation="none", method="heading_only", model_revision=None,
                        status="proposed", interpretation="A section heading only: nothing to link.",
                        notes={"reason": "section heading only"})
    links = []
    for c in done:
        if c["chunk_id"] in heading:
            keys = entity_keys.chunk_keys(f"{c['text'][:2000]}\n{chunk_context(title, c, artifact)}")
            links.append(_record(c, {**only_heading, "entity_keys": keys, "entity_key": _joined(keys)}))
        else:
            links += [_record(c, d if not c.get("segment") else {**d, "notes": {**d["notes"], "segment": c["segment"]}})
                      for d in next(decided)]
    skipped = dict(candidates=[], scores={}, entity_key="unresolved", entity_keys=[], stated_value=None, unit=None, period=None,
                   definition_id=None, canonical_definition_id=None, relation="none", interpretation=None,
                   method="not_processed", model_revision=None, status="not_processed",
                   notes={"limit": limit, "reason": "chunk limit reached"})
    for c in rest:
        keys = entity_keys.chunk_keys(f"{c['text'][:2000]}\n{chunk_context(title, c, artifact)}")
        links.append(_record(c, {**skipped, "entity_keys": keys, "entity_key": _joined(keys)}))
    for r in links:   # round 3d: the passage that writes the header number states its record
        tokens = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", r["span"]["text"]))
        add = [{"key": f"{t}.{c}={v}", "how": "stated", "note": note} for t, c, v, note in header
               if note.split("=", 1)[1] in tokens and f"{t}.{c}={v}" not in {k["key"] for k in r["entity_keys"]}]
        for t, c, v in [k["key"].replace("=", ".", 1).split(".", 2) for k in add]:   # the records its row names
            row = entity_keys.row(t, c, v) or {}
            add += [{"key": f"{parent}.{key}={row[fk]}", "how": "derived", "note": f"{t}.{c}={v} -> {fk}"}
                    for fk, parent, key in entity_keys.children.get(t, ()) if row.get(fk) in entity_keys.values(parent, key)]
        if lm.on("V2_LINK_FIXES"):   # K2: a key the link already carries is not written twice
            have = {k["key"] for k in r["entity_keys"]}
            add = [k for n, k in enumerate(add) if k["key"] not in have | {x["key"] for x in add[:n]}]
        if add:
            r["entity_keys"] = [*r["entity_keys"], *add]
            r["entity_key"] = _joined(r["entity_keys"])
    links = _inherit(links, entity_keys)
    links = _inherit_entity(links, entity_keys, foundation, entity) if entity else links
    links = _composite_keys(links, entity_keys) if lm.on("V2_LINK_FIXES") else links
    links = assign_records(links, entity_keys) if getattr(interpreter, "groups", False) else links
    links = amend(links, earlier or ()) if lm.on("V2_AMENDMENTS") else links
    links = _line_keys(links, entity_keys) if lm.p2("linekeys") else links
    return checked(links, foundation, mapper.cards) if foundation is not None else links


# ---------------------------------------------------------------- the given foundation (V2_FOUNDATION)

def _offer(foundation, mapper, interpreter, entity_keys, chunks, title, items, header=()):
    """Resolve the document's entity in code (the model only breaks a tie) and give every item the definition ids of the
    relationships of that entity and its neighbours; returns the entity. Unsure: None, the items stay as they are
    (round 2)."""
    text = "\n".join(c["text"][:2000] for c in chunks)
    ask = interpreter._ask if interpreter is not None and interpreter.available else None
    entity, why = fd.document_entity(foundation, entity_keys.model, entity_keys, text, title or "", ask=ask, header=header)
    if entity is None:
        return None
    by_field = {f"{c['dataset']}.{c['name']}": i for i, c in mapper.cards.items() if c.get("kind") == "field"}
    offer = list(dict.fromkeys(by_field[f] for f in foundation.offered_fields(entity) if f in by_field))
    for item in items:
        item["offer"], item["foundation"] = offer, {"entity": entity, "why": why}
    return entity


def _owners(foundation, cards):
    """{definition id: (entity, relationship)} for the value relationships of mapped entity types."""
    by_field = {f"{c['dataset']}.{c['name']}": i for i, c in cards.items() if c.get("kind") == "field"}
    out = {}
    for e in foundation.bound:
        for f, rn in foundation.relationship_fields(e).items():
            if f in by_field:
                out.setdefault(by_field[f], (e, rn))
    return out


def _amount(value):
    m = _VALUE_RE.search(re.sub(r"(?<=\d),(?=\d{3}\b)", "", str(value or "")))
    if not m or re.search(r"年|-|万|亿", m[0]):
        return None
    try:
        return fd.Decimal(m[0].replace(",", "."))
    except (ValueError, ArithmeticError):
        return None


_CHANGED = re.compile(r"(?i)\b(?:amend\w*|chang\w*|revis\w*|replac\w*|instead)\b|变更|修改|改为|调整|替换")


def checked(links, foundation, cards):
    """The foundation's checks on the links of one source. (1) A rule of the foundation (derived_by) whose every
    relationship has exactly one stated value in the source: a result that breaks it is flagged and kept as `is_about`,
    not as a stated fact. (2) Two values of one single-valued relationship (many-to-one) of one keyed record: when the
    later passage writes a change, the earlier value takes the role `earlier`; otherwise the later link is flagged."""
    owners = _owners(foundation, cards)
    facts = {}
    for k in links:
        if k.get("definition_id") in owners and k.get("relation") == "states_value_of" and k.get("stated_value") \
                and k.get("record_role") != "earlier" and k.get("status") != "rejected":
            facts.setdefault(fd._ref(*owners[k["definition_id"]]), []).append(k)
    for result, expression in fd.parsed_rules(foundation):
        refs = [result, *fd.references(expression)]
        values = {}
        for ref in refs:
            said = {_amount(k["stated_value"]) for k in facts.get(ref, ())}
            if len(said) != 1 or None in said:
                break
            values[ref] = said.pop()
        else:
            want = fd.evaluate(expression, values)
            if want is not None and abs(want - values[result]) > max(fd.Decimal("0.05"), abs(want) * fd.Decimal("0.0001")):
                for k in facts[result]:
                    check = {"rule": f"{result} = {expression}", "stated": k["stated_value"], "computed": str(want)}
                    k.update(relation="is_about", stated_value=None, notes={
                        **k["notes"], "ruleCheck": check, "flag": [*k["notes"].get("flag", []), {
                            "rule": "foundation_rule", "detail": f"{check['stated']} breaks {check['rule']} ({want})"}]})
    for ref, group in facts.items():
        entity, rn = ref.split(".", 1)
        r = foundation.entities[entity]["rels"][rn]
        group = [k for k in group if k.get("relation") == "states_value_of"]   # not a result a rule just flagged
        if r["multiplicity"] != "ManyToOne" or any(k.get("record_role") for k in group):
            continue
        records = {}
        for k in group:
            table = k["definition_id"].rsplit("/", 2)[-2]
            key = [x["key"] for x in k.get("entity_keys") or () if x["key"].split(".", 1)[0] == table]
            if len(key) == 1:
                records.setdefault(key[0], []).append(k)
        for key, same in records.items():
            same = sorted(same, key=lambda k: (k["span"].get("start", 0), k["chunk_id"]))
            if len({_norm(zh_text.normalise(k["stated_value"])) for k in same}) < 2:
                continue
            last = same[-1]
            if _CHANGED.search(last["span"]["text"]):
                table = key.split(".", 1)[0]
                for k in [x for x in same[:-1] if not _same(x["stated_value"], last["stated_value"])]:
                    taken = [g.rsplit("#", 1)[1] for g in (x.get("record_group") or "" for x in links) if g.startswith(table + "#")]
                    k.update(record_role="earlier", record_group=f"{table}#{1 + max([int(t) for t in taken if t.isdigit()] or [0])}",
                             notes={**k["notes"], "amendment": {"old": k["stated_value"], "new": last["stated_value"],
                                                                 "rule": "foundation_single_value"}})
            else:
                last["notes"] = {**last["notes"], "flag": [*last["notes"].get("flag", []), {
                    "rule": "two_values_one_record", "detail": f"{ref} of {key} is stated as "
                    + ", ".join(dict.fromkeys(k["stated_value"] for k in same))}]}
    return links


# ---------------------------------------------------------------- amendments (V2_AMENDMENTS)

# A number as written, never a prefix cut at a separator (F1): "28,794.15", "1 234,50", "2.5万".
# ponytail: a space-grouped number ("2 100") is one number; a list such as "clause 2 100 units" reads as one too.
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)(?:万|亿)?"
_VALUE = r"(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}-\d{2}-\d{2}|" + _NUMBER + ")"
_VALUE_RE = re.compile(_VALUE)
_BEFORE = r"(?:变更前|修改前|调整前|更改前|原[㐀-鿿]{0,4}|(?i:before|original|old|previous|prior|current)[A-Za-z ]{0,12})"   # F3: a row of a before/after table
_AFTER = r"(?:变更后|修改后|调整后|更改后|现[㐀-鿿]{0,4}|新[㐀-鿿]{0,4}|(?i:after|amended|new|revised|updated)[A-Za-z ]{0,12})"
_CHANGE = re.compile(
    r"由\s*[^\d，。；,;]{0,12}?" + _VALUE + r"[^\d，。；,;]{0,8}?(?:变更为|变更至|修改为|改为|调整为|调整至|增加至|增加到|减少至|"
    r"减少到|延长至|缩短至|变为|增至|减至|降至|延至|提高至|提高到|降低至|降低到|增加为|减少为|更改为)\s*[^\d，。；,;]{0,12}?" + _VALUE
    + r"|(?i:\bfrom)\s+(?:[A-Z]{3}\s?|[$€£]\s?)?" + _VALUE + r"(?:\s?[A-Za-z%]+)?\s+to\s+(?:[A-Z]{3}\s?|[$€£]\s?)?" + _VALUE
    + r"|" + _BEFORE + r"\s*[:：][^\d|\n]{0,20}?" + _VALUE + r"[^|\n]*\|\s*" + _AFTER + r"\s*[:：][^\d|\n]{0,20}?" + _VALUE)
_CLAUSE_REF = re.compile(r"原(?:合同|订单|协议)[^，。；]{0,20}?第([一二三四五六七八九十百零\d]+)条|(?i:\b(?:clause|section|article))\s+(\d+)\s+of\s+"
                         r"the\s+original")
_CLAUSE_WORDS = re.compile(r"第[一二三四五六七八九十百零\d]+[条项款]|(?i:\b(?:clause|section|article)\s+\d+(?:\.\d+)*)|"
                           r"[A-Za-z]+[\w-]*\d[\w-]*")
_UNIT = re.compile(r"\s*(个月|月|日|天|件|台|美元|元|(?i:days?|months?|units?|USD))")
_NEXT = re.compile(r"(?i)(?:第[一二三四五六七八九十百零\d]+条|[一二三四五六七八九十百零]+、|(?:clause|section|article)\s+\d+|\d{1,2}\.\s)")
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9-]*\d[A-Za-z0-9-]*")


_ROW_VALUE = re.compile(r"(?:[A-Z]{3}\s?|[$€£¥￥]\s?)?" + _VALUE + r"(?:\s?[A-Za-z%㐀-鿿]{1,6})?")


def _change_row(text):
    """V2_LINK_FIXES: (old, new) of a change row as the chunker writes it, "label | <header>: old | <header>: new" on
    one line (`chunk_index._change_rows`, by header words or by shape); else None. A cell that is a number or a date,
    with or without a currency or a unit, gives that number or date; any other cell is its own value."""
    text = text.strip()
    parts = [p.strip() for p in text.split(" | ")]
    cells = [re.fullmatch(r"[^:：]{1,40}[:：]\s*(\S.*)", p) for p in parts[-2:]]
    if "\n" in text or text.startswith(("#", "|")) or len(parts) < 3 or not all(cells):
        return None
    old, new = ((m := _ROW_VALUE.fullmatch(c[1])) and m[1] or c[1] for c in cells)
    return None if _same(old, new) else (old, new)


def _same(a, b):
    return _norm(zh_text.normalise(a)) == _norm(zh_text.normalise(b))


def _clause_start(text, number):
    text = text.lstrip("# ").strip()
    if number.isdigit():
        return bool(re.match(rf"(?i)(?:(?:clause|section|article)\s+)?{number}[.\s]", text))
    return text.startswith((f"第{number}条", f"{number}、"))


def _original(earlier, own_tokens):
    """The links of the original document: the one earlier source that shares an identifier (letters and digits) with
    this document, in passage order; else None."""
    by_source = {}
    for k in earlier:
        by_source.setdefault(k["source_id"], []).append(k)
    shared = [s for s, ks in by_source.items() if own_tokens & {t for k in ks for t in _IDENT.findall(k["span"]["text"])}]
    return sorted(by_source[shared[0]], key=lambda k: (k["span"].get("start", 0), k["chunk_id"])) if len(shared) == 1 else None


def _replaced_clause(text, ordered):
    """(definition id, canonical id, clause, source) of the clause of the original document (`ordered`, its links) an
    amendment passage names, when that clause's links state values of exactly one definition; else None."""
    ref = _CLAUSE_REF.search(text)
    if not ref or not ordered:
        return None
    number = ref[1] or ref[2]
    inside, found = False, {}
    for k in ordered:
        starts = _clause_start(k["span"]["text"], number)
        if not starts and inside and (_NEXT.match(k["span"]["text"].lstrip("# ")) if k["chunk_id"] != inside else False):
            break
        if starts and not inside:
            inside = k["chunk_id"]
        if inside and k.get("definition_id") and k.get("stated_value") is not None and k.get("status") != "rejected":
            found.setdefault(k["definition_id"], k.get("canonical_definition_id") or k["definition_id"])
    if len(found) != 1:
        return None
    (ident, canonical), = found.items()
    return ident, canonical, f"clause {number}", ordered[0]["source_id"]


def _stated_before(old, ordered):
    """(definition id, canonical id, what, source) of the one definition the original document states the old value
    of a change for; else None."""
    found = {k["definition_id"]: k.get("canonical_definition_id") or k["definition_id"] for k in ordered or ()
             if k.get("definition_id") and k.get("stated_value") is not None and k.get("status") != "rejected"
             and _same(k["stated_value"], old)}
    if len(found) != 1:
        return None
    (ident, canonical), = found.items()
    return ident, canonical, f"the value {old}", ordered[0]["source_id"]


def _group_table(k):
    """Name of a link's record group: the table of a field definition; a document-only concept has none, so its id."""
    ident = k.get("canonical_definition_id") or k["definition_id"]
    parts = ident.rsplit("/", 2)
    return parts[-2] if len(parts) == 3 else ident


def amend(links, earlier):
    """V2_AMENDMENTS, after every other step. (1) A passage that names a clause of the original document and that no link
    gives the clause's definition gets a link to that definition with the value it states (the new value of a change, or
    its one value), flagged `amended_clause`. (2) In a passage that changes a value ("由 A 变更为 B", "from A to B"), a
    link that carries A or B ends with B as its stated value, and A is linked to the same definition with the role
    `earlier` in its own record, never the reverse. A change no link carries takes the one definition the original
    document states its old value for, flagged `amended_value`.
    V2_LINK_FIXES. A change row (`_change_row`) is a change also when its values are words or its headers are not on
    the lists. (6a) When the one link of a change row names a definition without a value, the row's new value is
    written on it, flagged `change_row_value`; step (2) then adds the old value as `earlier`. No model call."""
    fixes = lm.on("V2_LINK_FIXES")
    own_tokens = {t for k in links for t in _IDENT.findall(k["span"]["text"])}
    ordered = _original(earlier, own_tokens) if earlier else None
    out = []
    for chunk in dict.fromkeys(k["chunk_id"] for k in links):
        group = [k for k in links if k["chunk_id"] == chunk]
        text = group[0]["span"]["text"]
        pairs = [tuple(g for g in m.groups() if g) for m in _CHANGE.finditer(text)]
        row = _change_row(text) if fixes else None
        pairs = pairs or ([row] if row else [])
        named = [k for k in group if k["definition_id"]]
        if row and len(named) == 1 and named[0].get("stated_value") is None and named[0].get("status") == "proposed":
            named[0].update(stated_value=row[1], notes={**named[0]["notes"], "flag": [*named[0]["notes"].get("flag", []), {
                "rule": "change_row_value", "detail": f"the model gave no value; {row[1]} is the new value of the change row"}]})
        made, target = [], _replaced_clause(text, ordered)
        if target:
            values = [new for _, new in pairs] or _VALUE_RE.findall(_CLAUSE_WORDS.sub(" ", _CLAUSE_REF.sub(" ", text)))
            made = [(target, values[0], "amended_clause")] if len(values) == 1 else []
        else:   # each change no link carries takes the one definition the original states its old value for
            made = [(found, new, "amended_value") for old, new in pairs if not any(
                k["definition_id"] and k.get("stated_value") and (_same(k["stated_value"], old) or _same(k["stated_value"], new))
                for k in group) and (found := _stated_before(old, ordered))]
        for target, value, rule in made:
            if not any(k["definition_id"] == target[0] for k in group):
                unit = _UNIT.match(text[text.index(value) + len(value):])
                link = {**group[0], "definition_id": target[0], "canonical_definition_id": target[1],
                        "relation": "states_value_of", "stated_value": value, "unit": unit[1] if unit else None,
                        "period": None, "status": "proposed", "notes": {**(group[0].get("notes") or {}), "flag": [
                            {"rule": rule, "detail": f"replaces {target[2]} of {target[3]}"}]}}
                group = [link] if len(group) == 1 and not group[0]["definition_id"] else [*group, link]
        for k in list(group):
            if not k["definition_id"] or k.get("stated_value") is None:
                continue
            for old, new in pairs:
                if k.get("record_role") == "earlier" or not (_same(k["stated_value"], old) or _same(k["stated_value"], new)):
                    continue
                note, kin = {"old": old, "new": new}, [x for x in group if x is not k and x["definition_id"] == k["definition_id"]]
                if _same(k["stated_value"], old) and any(_same(x["stated_value"] or "", new) for x in kin):
                    k.update(record_role="earlier", notes={**k["notes"], "amendment": note})   # the model linked both
                    break
                k.update(stated_value=new, notes={**k["notes"], "amendment": note})
                if not any(_same(x["stated_value"] or "", old) for x in kin):
                    table = _group_table(k)
                    taken = [g.rsplit("#", 1)[1] for g in (x.get("record_group") or "" for x in links + out + group)
                             if g.startswith(table + "#")]
                    n = 1 + max([int(t) for t in taken if t.isdigit()] or [0])
                    group.append({**k, "stated_value": old, "record_role": "earlier", "record_group": f"{table}#{n}",
                                  "notes": {**k["notes"], "amendment": note}})
                break
        out += group
    return out


# ---------------------------------------------------------------- stated records and roles (V2_LINK_GROUPS)

IMPLIED_ROLE = {"identity_verification": "reference"}   # a value stated to pass the identity check is a reference


def role_of(link):
    """The role of a link's stated record: `subject` when it has none (every link made before V2_LINK_GROUPS)."""
    if (link.get("notes") or {}).get("noRecord"):   # V2_LINK_ROUND2: an allegation is no record, so it is no subject
        return link.get("record_role")
    return link.get("record_role") or "subject"


def _check(notes, word):
    notes["groupCheck"] = f"{notes['groupCheck']}; {word}" if notes.get("groupCheck") else word


def assign_records(links, entity_keys):
    """Stated records of the links of one or more sources (records stay in passage order). The model chose a group
    number and a role per link; code decides. A part is the links of one passage, one canonical table and one model
    group. Checks, in order: the group is a number from 1 to MAX_GROUP; every value of the part is in its passage; one
    value per field; the roles of a part agree (a role off the list is dropped first). A failed part keeps no group and
    no role, as before this change, with the reason in `notes.groupCheck`. A part joins the open record of its table
    when that record ended in the same or the previous passage, of a different model group only in another passage,
    with no other value of a field, and with the same role (or one missing); else it opens `<table>#<n>`. A source
    with one record of a table makes it the subject. A value in the identity check segment is a reference by position;
    a different final role is flagged in `notes.roleReview`, never decided silently. A second link of one definition
    in one passage and one record (or none) is dropped, as the decision step did before."""
    round2 = lm.round2()
    position, parts = {}, {}
    for k in links:
        position.setdefault((k["source_id"], k["chunk_id"]), len(position))
    for k in links:
        notes = k.get("notes") or {}
        canonical = k.get("canonical_definition_id") or ""
        if "modelGroup" not in notes or not k.get("definition_id") or "/field/" not in canonical or (
                k.get("stated_value") is None and "stated_value_not_in_passage" not in notes.get("guards", ())):
            continue
        if round2 and "allegation_is_not_a_recorded_value" in notes.get("guards", ()):   # A4
            notes["noRecord"] = "allegation"
            continue
        if round2 and lm.approximate(k["stated_value"], k["span"]["text"]):   # A4: "almost 900" is a claim, not a record
            notes["noRecord"] = "approximate"
            continue
        group = notes["modelGroup"]
        if group is not None and not (type(group) is int and 1 <= group <= MAX_GROUP):
            _check(notes, "group_not_a_number")
            continue
        table = canonical.rsplit("/", 2)[1]
        parts.setdefault((k["source_id"], k["chunk_id"], table, group or 1), []).append(k)
    opened, records = {}, []
    owners = {parent for parent, _ in entity_keys.parents.values()}   # a table others refer to (a customer, an account)
    for (source, chunk, table, group), part in parts.items():
        if round2:   # A2: a failed value check takes only its own link out of the record
            kept = []
            for k in part:
                same = {_norm(x["stated_value"]) for x in part if x["stated_value"] is not None
                        and x["canonical_definition_id"] == k["canonical_definition_id"]}
                bad = ("value_not_in_passage" if k["stated_value"] is None or _norm(k["stated_value"]) not in
                       _norm(k["span"]["text"]) else "one_value_per_field" if len(same) > 1 else None)
                _check(k["notes"], bad) if bad else kept.append(k)
            part = list({(k["canonical_definition_id"], _norm(k["stated_value"])): k for k in reversed(kept)}.values())[::-1]
            if not part:
                continue
        roles = set()
        for k in part:
            role = k["notes"].get("modelRole")
            if role is not None and role not in ROLES:
                _check(k["notes"], "role_not_on_list")
            elif role is not None:
                roles.add(role)
        fields = [k["canonical_definition_id"] for k in part]
        failed = ("value_not_in_passage" if any(k["stated_value"] is None or _norm(k["stated_value"]) not in
                                                _norm(k["span"]["text"]) for k in part)
                  else "one_value_per_field" if len(set(fields)) != len(fields)
                  else "roles_disagree" if len(roles) > 1 else None)
        if failed:
            for k in part:
                _check(k["notes"], failed)
            continue
        role, here = next(iter(roles), None), position[source, chunk]
        values = {k["canonical_definition_id"]: _norm(k["stated_value"]) for k in part}
        record, key = opened.get((source, table)), None
        implied = IMPLIED_ROLE.get(part[0]["notes"].get("segment")) if round2 and table not in owners else None
        if round2:   # A3: one stated identifier is one record of its source
            columns = entity_keys.keys.get(table, ())   # two identifier columns (order, line) do not name a record alone
            key = next((v for f, v in values.items() if len(columns) == 1 and f.rsplit("/", 1)[1] == columns[0]), None)
            same = next((r for r in records if key and r["source"] == source and r["table"] == table and r["key"] == key), None)
        if round2 and same:
            record = opened[source, table] = same
        elif record is None or round2 and (record["implied"] != implied or key and record["key"] and record["key"] != key) or here - record["last"] > 1 or record["chunks"].get(chunk, group) != group \
                or any(record["values"].get(f, v) != v for f, v in values.items()) \
                or None not in (record["role"], role) and record["role"] != role:
            record = {"source": source, "table": table, "last": here, "chunks": {}, "values": {}, "role": None, "links": [], "implied": implied, "key": None,
                      "name": f"{table}#{sum(r['source'] == source and r['table'] == table for r in records) + 1}"}
            records.append(record)
            opened[source, table] = record
        record["key"] = record["key"] or key
        record["last"], record["role"] = here, record["role"] or role
        record["chunks"][chunk] = group
        record["values"].update(values)
        record["links"] += part
    for record in records:
        single = sum(r["source"] == record["source"] and r["table"] == record["table"] for r in records) == 1
        role = record["implied"] or ("subject" if single else record["role"])   # A1: code decides in the identity check
        for k in record["links"]:
            k["record_group"] = record["name"]
            if role:
                k["record_role"] = role
            if single and not record["implied"] and record["role"] not in (None, "subject"):
                _check(k["notes"], "single_record")
            column = k["canonical_definition_id"].rsplit("/", 1)[1]
            implied = IMPLIED_ROLE.get(k["notes"].get("segment"))
            if implied and implied != role_of(k) and column not in entity_keys.keys.get(record["table"], ()):
                k["notes"]["roleReview"] = {"segment": k["notes"]["segment"], "implied": implied, "role": role_of(k)}
    seen, out = set(), []
    for k in links:   # the store keeps one link per passage, definition and record
        key = (k["source_id"], k["chunk_id"], k.get("definition_id") or "", k.get("record_group") or "")
        if key in seen:
            kept = next(x for x in out if (x["source_id"], x["chunk_id"], x.get("definition_id") or "",
                                           x.get("record_group") or "") == key)
            kept["notes"] = {**kept["notes"], "dropped": [*kept["notes"].get("dropped", []),
                                                          "duplicate definition with no separate record"]}
            continue
        seen.add(key)
        out.append(k)
    for k in out:   # V2_KEY_MATCH: an attached key names the one record of its table in the passage
        for note in (k.get("notes") or {}).get("keyMatch", ()):
            table = note.get("key", "").split(".", 1)[0]
            named = {x["record_group"] for x in out if (x["source_id"], x["chunk_id"]) == (k["source_id"], k["chunk_id"])
                     and x.get("record_group", "").rsplit("#", 1)[0] == table}
            if table and len(named) == 1:
                note["group"] = next(iter(named))
    return out


# ---------------------------------------------------------------- store and overlay

class EvidenceLinks:
    def __init__(self, database):
        self.database = database
        database.sql(_DDL)

    def replace(self, dataset, source_id, links):
        """Swap every link of one source in one transaction. Re-ingest is idempotent."""
        rows = ",\n".join("(" + ", ".join((
            _lit(dataset), _lit(k["chunk_id"]), _lit(source_id), _lit(k["source_revision"]), _jsonb(k["span"]),
            _opt(k["definition_id"]), _opt(k.get("canonical_definition_id")), _lit(k["relation"]), _opt(k["stated_value"]), _opt(k["unit"]),
            _opt(k["period"]), _lit(k["entity_key"]), _jsonb(k.get("entity_keys", [])), _opt(k["interpretation"]), _jsonb(k["candidates"]),
            _jsonb(k["scores"]), _lit(k["method"]), _opt(k["model_revision"]), _lit(k["status"]),
            _lit(k["actor"]), _jsonb(k["notes"]), _opt(k.get("record_group")), _opt(k.get("record_role")))) + ")"
            for k in links)
        insert = f"""INSERT INTO v2_evidence_links (dataset, chunk_id, source_id, source_revision, span, definition_id,
            canonical_definition_id, relation, stated_value, unit, period, entity_key, entity_keys, interpretation, candidates, scores, method,
            model_revision, status, actor, notes, record_group, record_role) VALUES {rows};""" if links else ""
        self.database.sql(f"BEGIN;\nDELETE FROM v2_evidence_links WHERE dataset = {_lit(dataset)} "
                          f"AND source_id = {_lit(source_id)};\n{insert}\nCOMMIT;")

    def read(self, dataset, source_id=None):
        where = "dataset = :'dataset'" + (" AND source_id = :'source'" if source_id else "")
        params = {"dataset": dataset, **({"source": source_id} if source_id else {})}
        output = self.database.sql(f"""
            SELECT COALESCE(jsonb_agg(to_jsonb(t) - 'dataset' - 'link_id' ORDER BY source_id, (span->>'start')::int, chunk_id, link_id),
                            '[]'::jsonb)
            FROM v2_evidence_links t WHERE {where};""", **params)
        links = json.loads(output)
        for k in links:
            for name in RECORD_FIELDS:
                if k.get(name) is None:
                    k.pop(name, None)
        return links


def overlay(links, mappings, observations, canonical=lambda ident: ident):
    """Apply human corrections to links. `mappings` come from the corrected read of the same source."""
    quotes = {o["id"]: o["quote"] for o in observations}
    fixes = sorted(((quotes[m["observationId"]], m) for m in mappings
                    if m.get("correctionAction") in ("replace", "remove") and m.get("observationId") in quotes),
                   key=lambda pair: pair[1]["observationId"])
    out = []
    for link in links:
        text = link["span"]["text"]
        siblings = [k for k in links if k.get("chunk_id") == link.get("chunk_id")]
        # a correction names the link it replaces; with several links in a chunk only that link changes
        # (a name that matches none of them falls on the first link of the chunk)
        replace = next((m for q, m in fixes if q in text and m["correctionAction"] == "replace"
                        and (m.get("originalTargetId") in (None, link.get("definition_id"))
                             or (siblings[0] is link and m.get("originalTargetId") not in
                                 {k.get("definition_id") for k in siblings}))), None)
        remove = next((m for q, m in fixes if q in text and m["correctionAction"] == "remove"
                       and m.get("originalTargetId") == link.get("definition_id")), None)
        fix = replace or remove
        if fix is None:
            out.append(link)
            continue
        actor, at = fix.get("correctionActor") or "reviewer", fix.get("correctionAt")
        notes = {**link.get("notes", {}), "originalDefinitionId": link["definition_id"],
                 "originalStatus": link["status"]}
        if replace:
            out.append({**link, "definition_id": replace["targetId"], "canonical_definition_id": canonical(replace["targetId"]), "relation": "is_about", "stated_value": None,
                        "unit": None, "period": None, "status": "corrected",
                        "actor": actor, "recorded_at": at, "notes": notes})
        else:
            out.append({**link, "status": "rejected", "actor": actor, "recorded_at": at, "notes": notes})
    return out


def to_jsonl(links):
    return "".join(json.dumps(link, ensure_ascii=False, sort_keys=True) + "\n" for link in links)
