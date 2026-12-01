"""Concept search (plan 2026-11-26-v2-5-concept-search): layers L0, L1, L4, L5 and the Output A and B helpers of L2.

L0  `descriptor_rows`: one row per metric, field, listed field value, catalog concept, ontology entity type,
    relationship and value type, with labels in both languages, synonyms, definition, sentence forms, value synonyms,
    the definitions it resolves to, what it depends on, review status, revision, scope and the sources it was written
    from. Exact SQL expressions are never searchable text.
L1  `DescriptorIndex` / `search_descriptors`: a keyword leg (English column with stemming, Chinese column with ICU
    segmentation, as the passage index) and a meaning leg, fused by `fuse`. Scope and withheld sources are pre-filters.
L4  `closure`: what a found definition declares it needs (date field, required filters, join keys, mapped fields).
L5  `decide`: proceed, clarify (two real labels) or abstain (with the reason), from code rules.
L2  `passage_labels`, `label_texts`, `approved_link_counts`, `synonym_proposals`; the passage search itself is
    `ChunkIndex.search_concept`.

Built from stored inputs only (model file, published catalog, ontology folder, listed values): no OCR, no linking.
"""

import json
import math
from pathlib import Path
import re

from .core import atomic_json
from .chunk_index import _q
from . import zh_text

TABLE = "descriptors"
REFERENCE = "reference, not approved"      # ontology rows: reference ontologies, not approved by a business owner
APPROVED = "approved"
UNUSABLE = ("audit", REFERENCE)            # never chosen to proceed on their own; still searchable
LEG_DEPTH = 50                             # rows each leg returns before fusion
RRF_K = 60
# Fusion rule, chosen on the development pairs (scratchpad cs1, 26 November 2026): see `fuse`.
FUSION = "keep:3"
FLOOR, MARGIN = 0.70, 0.04                 # decide(): similarity floor and margin, chosen on the development pairs

_CJK = zh_text.has_cjk


# ---------------------------------------------------------------- text helpers

def _words(name):
    """"OrderDate", "order_date", "Sales_SalesOrderHeader" -> "Order Date", "order date", "Sales Sales Order Header"."""
    name = re.sub(r"[_/.]", " ", str(name or ""))
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name).strip()


def _first_sentence(text, limit=240):
    text = " ".join(str(text or "").split())
    end = re.search(r"(?<=[.。!?！？])\s", text)
    text = text[:end.start()] if end else text
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0]


def _clean(term):
    """A term as an FTS query: punctuation the query parser reads as syntax becomes a space."""
    return " ".join(re.sub(r"[^\w\s]", " ", str(term)).split())


def _texts(row):
    """Fill the searchable columns and the embedding text of a row from its names. Never an SQL expression."""
    names = [row["label_en"], row["label_zh"], *row["synonyms"], *row["value_synonyms"], *row["sentence_forms"],
             *row.get("_names", ())]
    names = list(dict.fromkeys(n for n in names if n and str(n).strip()))
    evidence = list(row.get("_evidence", ()))       # L2 d: keyword text only, never the embedding text
    row["text"] = " | ".join([n for n in names if not _CJK(n)] + [_first_sentence(row["definition"])]
                             + [e for e in evidence if not _CJK(e)])
    row["text_cjk"] = " | ".join([n for n in names if _CJK(n)] + [e for e in evidence if _CJK(e)]) or None
    label = row["label_en"] or row["label_zh"]
    also = [n for n in names if n != label]
    row["embed_text"] = ". ".join(x for x in (label, ("Also: " + ", ".join(also)) if also else "",
                                               row["definition"], row.get("_context", "")) if x)
    return row


def _row(dataset, ident, kind, label, *, synonyms=(), definition="", sentence_forms=(), value_synonyms=(),
         resolves_to=(), depends_on=(), status=APPROVED, revision="", source_ids=(), names=(), context=""):
    cjk = _CJK(label or "")
    synonyms = list(dict.fromkeys(s for s in synonyms if s and s != label))
    return {"id": ident, "scope": dataset, "kind": kind,
            "label_en": "" if cjk else (label or ""),
            "label_zh": label if cjk else next((s for s in synonyms if _CJK(s)), ""),
            "synonyms": synonyms, "definition": " ".join(str(definition or "").split()),
            "sentence_forms": list(sentence_forms), "value_synonyms": list(dict.fromkeys(value_synonyms)),
            "resolves_to": list(dict.fromkeys(resolves_to)), "depends_on": list(dict.fromkeys(depends_on)),
            "status": status, "revision": revision or "", "source_ids": list(dict.fromkeys(source_ids)),
            "_names": list(names), "_context": context}


def _helios(meta):
    for ext in (meta or {}).get("custom_extensions") or []:
        if ext.get("vendor_name") == "HELIOS":
            raw = ext.get("data")
            return json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    return {}


# ---------------------------------------------------------------- L0: descriptor rows

def _model_prefix(dataset, records):
    first = next((r["source_id"] for r in records), "m/x")
    return f"{dataset}:definition:{first.split('/', 1)[0]}/"


def model_graph(dataset, records):
    """What the closure reads: field ids by (table, column), metric needs, declared joins."""
    prefix = _model_prefix(dataset, records)
    fields, metrics, joins = {}, {}, []
    for r in records:
        kind, local = r["source_id"].split("/", 2)[1:]
        if kind == "field":
            table, column = local.split("/")[-2:]
            fields[table, column] = prefix + r["source_id"].split("/", 1)[1]
        elif kind == "relationship":
            m = r["source_metadata"]
            joins.append((m.get("from"), list(m.get("from_columns") or ()), m.get("to"), list(m.get("to_columns") or ())))
    for r in records:
        kind = r["source_id"].split("/")[1]
        if kind != "metric":
            continue
        h = _helios(r["source_metadata"])
        table = h.get("dataset") or next(iter(r.get("input_tables") or ()), None)

        def field(ref):
            t, _, c = str(ref).rpartition(".")
            t = t or table
            return fields.get((t, c)) or f"{prefix}field/{t}/{c}"     # an id the model lacks is reported as missing
        date = field(h["time_field"]) if h.get("time_field") else None
        filters = [field(f) for f in h.get("required_filters") or {}]
        metrics[prefix + r["source_id"].split("/", 1)[1]] = {"table": table, "date": date, "filters": filters}
    return {"prefix": prefix, "fields": fields, "tables": {i: t for (t, _), i in fields.items()},
            "metrics": metrics, "joins": joins, "ids": set(fields.values()) | set(metrics)}


def model_rows(dataset, records, *, model_source, values=None):
    """Metrics, fields (audit fields are marked `audit`) and listed field values of one semantic model."""
    graph = model_graph(dataset, records)
    prefix, out = graph["prefix"], []
    tables = {r["source_id"].split("/")[-1]: r for r in records if r["source_id"].split("/")[1] == "dataset"}
    for r in records:
        kind = r["source_id"].split("/")[1]
        if kind not in ("metric", "field"):
            continue
        ident = prefix + r["source_id"].split("/", 1)[1]
        sem, meta, h = r["semantics"], r["source_metadata"], _helios(r["source_metadata"])
        name = r["source_id"].rsplit("/", 1)[-1]
        label = sem.get("label") or meta.get("label") or _words(name)
        table = h.get("dataset") if kind == "metric" else r["source_id"].split("/")[-2]
        about = tables.get(table)
        context = f"Table: {(about or {}).get('semantics', {}).get('label') or _words(table)}." if table else ""
        role = sem.get("role") or h.get("role")
        status = "audit" if role == "audit" else h.get("review_state") or APPROVED
        need = graph["metrics"].get(ident, {})
        out.append(_row(dataset, ident, kind, label, synonyms=sem.get("synonyms") or (), definition=r["definition"],
                        resolves_to=[ident], depends_on=[x for x in (need.get("date"), *need.get("filters", ())) if x],
                        status=status, revision=r.get("revision"), source_ids=[model_source], names=[_words(name)],
                        context=context + (" Example questions: " + " ".join(sem["examples"][:3]) if sem.get("examples") else "")))
        if kind != "field":
            continue
        meanings = sem.get("values") if isinstance(sem.get("values"), dict) else {}
        for value in dict.fromkeys([*meanings, *((values or {}).get(ident) or ())]):
            meaning = meanings.get(value) or ""
            out.append(_row(dataset, f"{ident}={value}", "value", str(value), definition=meaning,
                            resolves_to=[ident], depends_on=[ident], status=status, revision=r.get("revision"),
                            source_ids=[model_source], context=f"A value of {label}."))
    return out


def catalog_rows(dataset, concepts, *, evidence_text=None):
    """Approved (`corrected`) concepts of the published catalog. `evidence_text` (L2 d, optional): {concept id: the
    first sentences of a few approved evidence passages}, appended to the concept's keyword text only."""
    out = []
    for c in concepts:
        if c.get("status") != "corrected":
            continue
        evidence = c.get("evidence") or {}
        sources = [r["sourceId"] for r in evidence.get("refs") or () if isinstance(r, dict) and r.get("sourceId")]
        defs = [k["definition_id"] for k in c.get("links") or () if k.get("definition_id") and k.get("status") != "rejected"]
        ident = f"{dataset}:concept:{c['id']}"
        row = _row(dataset, ident, "concept", c.get("label") or c["id"], synonyms=c.get("synonyms") or (),
                   definition=c.get("definition"), resolves_to=[ident, *defs], status=APPROVED,
                   revision=evidence.get("catalog_version") or "", source_ids=sources,
                   context=f"Kind: {c.get('type')}." if c.get("type") else "")
        row["_evidence"] = list((evidence_text or {}).get(c["id"]) or ())
        out.append(row)
    return out


def load_ontology(folder):
    """{ontology, mapping, coverage} of one reference ontology folder: the ontology, its model mapping and the
    coverage table (catalog concept id -> ontology elements). Missing files give empty parts."""
    import yaml
    folder = Path(folder)
    def read(pattern):
        found = sorted(folder.glob(pattern))
        return yaml.safe_load(found[0].read_text()) if found else {}
    coverage = {}
    table = folder / "coverage.md"
    for line in table.read_text().splitlines() if table.exists() else ():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and cells[0].startswith("`"):
            elements = [re.sub(r"\s*\((?:entity|value) type\)", "", e).strip() for e in cells[3].split(",")]
            coverage[cells[0].strip("`")] = [e for e in elements if e and e != "not modelled"]
    return {"ontology": read("*_ontology.yaml"), "mapping": read("*_model.mapping.yaml"), "coverage": coverage}


def _mapped(node, out, relationship=None):
    """(relationship or None, expression) pairs anywhere in a mapping document."""
    if isinstance(node, dict):
        relationship = node.get("relationship", relationship)
        if isinstance(node.get("expression"), str):
            out.append((relationship, node["expression"]))
        for value in node.values():
            _mapped(value, out, relationship)
    elif isinstance(node, list):
        for value in node:
            _mapped(value, out, relationship)
    return out


def ontology_rows(dataset, ontology, fields=None, *, revision=""):
    """Entity types, relationships and value types of a reference ontology, status REFERENCE. `fields`:
    {(table, column): definition id}, to resolve mapping expressions to model fields."""
    onto, mapping, coverage = ontology.get("ontology") or {}, ontology.get("mapping") or {}, ontology.get("coverage") or {}
    ai = onto.get("ai_context") or {}
    concept_syn, rel_syn, value_syn = (ai.get(k) or {} for k in ("concept_synonyms", "relationship_synonyms", "value_synonyms"))
    revision = revision or str(onto.get("version") or "")
    fields = fields or {}
    pid = f"{dataset}:ontology:"
    catalog = {}
    for concept, elements in coverage.items():
        for e in elements:
            catalog.setdefault(e, []).append(f"{dataset}:concept:{concept}")

    def resolve(expression):
        return [fields[t, c] for t, c in re.findall(r"\b([A-Za-z]\w*)\.([A-Za-z]\w*)\b", expression) if (t, c) in fields]
    maps = {}            # "Concept.relationship" or "Concept" -> field ids
    for cm in mapping.get("concept_mappings") or ():
        for rel, expression in _mapped(cm, []):
            maps.setdefault(f"{cm['concept']}.{rel}" if rel else cm["concept"], []).extend(resolve(expression))
        ids = [f for rel, expression in _mapped(cm.get("object_mappings") or [], []) for f in resolve(expression)]
        maps.setdefault(cm["concept"], []).extend(ids)
    elements = onto.get("ontology") or []
    known = {e["concept"] for e in elements if isinstance(e, dict) and e.get("concept")}
    out, by_role = [], {}
    for e in elements:
        if not isinstance(e, dict) or e.get("type") != "EntityType":
            continue
        name = e["concept"]
        out.append(_row(dataset, pid + name, "entity", _words(name), synonyms=concept_syn.get(name) or (),
                        definition=e.get("description"), resolves_to=[*maps.get(name, ()), *catalog.get(name, ())],
                        status=REFERENCE, revision=revision))
        for rel in e.get("relationships") or ():
            key = f"{name}.{rel['name']}"
            roles = [r.get("concept") for r in rel.get("roles") or () if isinstance(r, dict)]
            forms = [re.sub(r"[{}]", "", v) for v in rel.get("verbalizes") or ()]
            targets = [*maps.get(key, ()), *catalog.get(key, ())]
            for role in roles:
                by_role.setdefault(role, []).extend(maps.get(key, ()))
            out.append(_row(dataset, pid + key, "relationship", f"{_words(name)} {_words(rel['name'])}".lower(),
                            synonyms=rel_syn.get(key) or (), definition=rel.get("description"), sentence_forms=forms,
                            resolves_to=targets, depends_on=[pid + name, *(pid + r for r in roles if r in known)],
                            status=REFERENCE, revision=revision))
    for e in elements:
        if isinstance(e, dict) and e.get("type") == "ValueType":
            name = e["concept"]
            values = value_syn.get(name) or {}
            out.append(_row(dataset, pid + name, "value_type", _words(name), synonyms=concept_syn.get(name) or (),
                            definition=e.get("description"), value_synonyms=[s for v in values.values() for s in v],
                            resolves_to=[*by_role.get(name, ()), *catalog.get(name, ())], status=REFERENCE, revision=revision))
            for code, words in values.items():
                out.append(_row(dataset, f"{pid}{name}={code}", "value", str(code), synonyms=words,
                                resolves_to=list(dict.fromkeys(by_role.get(name, ()))), depends_on=[pid + name],
                                status=REFERENCE, revision=revision, context=f"A value of {_words(name)}."))
    return out


def descriptor_rows(dataset, *, records=(), model_source=None, catalog=(), ontology=None, values=None, evidence_text=None):
    """L0: every descriptor row of one dataset, built from stored inputs. An ontology value whose code is a listed
    value of the field it maps to adds its words to that model value row instead of a row of its own."""
    rows = model_rows(dataset, records, model_source=model_source, values=values) if records else []
    rows += catalog_rows(dataset, catalog, evidence_text=evidence_text)
    if ontology:
        graph = model_graph(dataset, records) if records else {"fields": {}}
        onto = ontology_rows(dataset, ontology, graph["fields"])
        by_id = {r["id"]: r for r in rows}
        for r in onto:
            twin = [by_id.get(f"{f}={r['label_en']}") for f in r["resolves_to"]] if r["kind"] == "value" else []
            if any(twin):
                for t in filter(None, twin):
                    t["value_synonyms"] = list(dict.fromkeys(t["value_synonyms"] + r["synonyms"]))
            else:
                rows.append(r)
    return [_texts(r) for r in rows]


# ---------------------------------------------------------------- L1: index and search

def _schema(dimension):
    import pyarrow as pa
    s, ls = pa.string(), pa.list_(pa.string())
    return pa.schema([("id", s), ("scope", s), ("kind", s), ("label_en", s), ("label_zh", s), ("synonyms", ls),
                      ("definition", s), ("sentence_forms", ls), ("value_synonyms", ls), ("resolves_to", ls),
                      ("depends_on", ls), ("status", s), ("revision", s), ("source_ids", ls), ("text", s),
                      ("text_cjk", s), ("embed_text", s), ("vector", pa.list_(pa.float32(), dimension))])


def _cosine(a, b):
    if a is None or b is None:
        return None
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else None


def fuse(legs, rule=None, keyword=("keyword", "text")):
    """[(id, score, {leg: rank})] from {leg: ids in rank order}.

    rule "rrf": reciprocal rank fusion, sum of 1 / (60 + rank).
    rule "weighted:W": the same with the keyword legs weighted W.
    rule "keep:K": the first K hits of each keyword leg come first (in keyword order), the rest by reciprocal rank
    fusion. The stage 1 measurement found that plain fusion pulls strong keyword hits out of the top 10."""
    rule = rule or FUSION
    name, _, arg = rule.partition(":")
    weight = float(arg) if name == "weighted" else 1.0
    ranks, score = {}, {}
    for leg, ids in legs.items():
        for rank, ident in enumerate(dict.fromkeys(ids), 1):
            ranks.setdefault(ident, {})[leg] = rank
            score[ident] = score.get(ident, 0.0) + (weight if leg in keyword else 1.0) / (RRF_K + rank)
    order = sorted(score, key=lambda i: (-score[i], i))
    if name == "keep":
        kept = [i for leg in keyword for i in legs.get(leg, ())[:int(arg)]]
        kept = list(dict.fromkeys(sorted(kept, key=lambda i: (min(r for l, r in ranks[i].items() if l in keyword), -score[i]))))
        order = kept + [i for i in order if i not in kept]
    return [(i, score[i], ranks[i]) for i in order]


def _stated(row, question):
    """The longest name of the row (label, synonym or value synonym) the question states word for word, else ""."""
    q = question.casefold()
    best = ""
    for name in (row["label_en"], row["label_zh"], *row["synonyms"], *row["value_synonyms"]):
        n = (name or "").casefold().strip()
        if len(n) < (2 if _CJK(n) else 3) or len(n) <= len(best):
            continue
        if (n in q) if _CJK(n) else re.search(r"(?<![\w])" + re.escape(n) + r"(?:s|es)?(?![\w])", q):
            best = n
    return best


class DescriptorIndex:
    """The descriptor table, a LanceDB table beside the passage table (same root, same embedding space)."""

    def __init__(self, root, space):
        import lancedb
        self.root, self.space = Path(root), space
        self.root.mkdir(parents=True, exist_ok=True)
        manifest = self.root / "embedding-space.json"
        from dataclasses import asdict
        if manifest.exists() and json.loads(manifest.read_text()) != asdict(space):
            raise ValueError("embedding space mismatch")
        atomic_json(manifest, asdict(space))
        self.db = lancedb.connect(str(self.root / "lance"))
        try:
            self.table = self.db.open_table(TABLE)
        except ValueError:
            self.table = None

    def build(self, rows, embedder=None):
        """Write `rows` as the whole table. Rows without a vector are embedded when an embedder is given; a failed
        embedding keeps the rows (the keyword leg still finds them)."""
        import pyarrow as pa
        rows = [dict(r) for r in rows]
        todo = [r for r in rows if r.get("vector") is None]
        status = "embedded"
        if todo and embedder is not None:
            try:
                vectors = embedder.embed([r["embed_text"] for r in todo])
                if len(vectors) != len(todo) or any(len(v) != self.space.dimension for v in vectors):
                    raise ValueError("wrong embedding shape")
                for r, v in zip(todo, vectors):
                    r["vector"] = [float(x) for x in v]
            except Exception as error:  # noqa: BLE001 - a provider failure must never lose the rows
                status = "not embedded: " + type(error).__name__
        elif todo:
            status = "not embedded: no embedder"
        schema = _schema(self.space.dimension)
        self.table = self.db.create_table(TABLE, pa.Table.from_pylist(rows, schema=schema), mode="overwrite",
                                          on_bad_vectors="null")     # a row without a vector stays for the keyword leg
        self._indexes()
        return {"rows": len(rows), "embedded": sum(r.get("vector") is not None for r in rows), "status": status}

    def rebuild(self, embedder=None):
        """Re-index from the stored rows; only rows without a vector are embedded."""
        return self.build(self.table.to_arrow().to_pylist(), embedder)

    def _indexes(self):
        from lancedb.index import FTS, BTree
        t = self.table
        if not t.count_rows():
            return
        t.create_index("text", config=FTS(with_position=True, num_workers=1), replace=True)
        if t.count_rows("text_cjk IS NOT NULL"):
            t.create_index("text_cjk", config=FTS(with_position=True, base_tokenizer="icu", num_workers=1), replace=True)
        t.create_index("scope", config=BTree(), replace=True)

    def search(self, question, scopes, *, vector=None, kinds=None, exclude_sources=(), limit=10, fusion=None,
               depth=LEG_DEPTH):
        """{"candidates": [...], "mode", "rejected"?}: each candidate is a row (no vector) with `score`, `legs`
        ({leg: rank}), `similarity` (cosine to the question vector, when given) and `stated` (a name the question
        states word for word)."""
        if not scopes or not 1 <= limit <= 100:
            return {"mode": "none", "candidates": []}
        if self.table is None or not self.table.count_rows():
            return {"mode": "none", "candidates": []}
        where = f"scope IN ({', '.join(_q(s) for s in scopes)})"
        if kinds:
            where += f" AND kind IN ({', '.join(_q(k) for k in kinds)})"
        if exclude_sources:
            where += f" AND NOT array_has_any(source_ids, [{', '.join(_q(s) for s in exclude_sources)}])"
        question = (question or "").strip()
        legs, rows, extra = {}, {}, {}
        text = _clean(question)
        if text:
            column = "text_cjk" if _CJK(text) else "text"
            try:
                hits = (self.table.search(text, query_type="fts", fts_columns=column).where(where, prefilter=True)
                        .limit(depth).to_list())
                legs["keyword"] = [h["id"] for h in hits]
                rows.update({h["id"]: h for h in hits})
            except Exception as error:  # noqa: BLE001 - a rejected query costs the keyword leg only
                extra["rejected"] = type(error).__name__
        if vector is not None:
            hits = (self.table.search(list(vector)).distance_type("cosine").where(where + " AND vector IS NOT NULL",
                                                                                  prefilter=True).limit(depth).to_list())
            legs["meaning"] = [h["id"] for h in hits]
            for h in hits:
                rows.setdefault(h["id"], h)
        out = []
        for ident, score, ranks in fuse(legs, fusion)[:limit]:
            row = {k: v for k, v in rows[ident].items() if k not in ("vector", "embed_text") and not k.startswith("_")}
            row.update(score=score, legs=ranks, similarity=_cosine(vector, rows[ident].get("vector")),
                       stated=_stated(row, question))
            out.append(row)
        mode = "hybrid" if len(legs) == 2 else next(iter(legs), "none")
        return {"mode": mode, "candidates": out, **extra}


def search_descriptors(index, question, scopes, kinds=None, limit=10, *, vector=None, exclude_sources=(), fusion=None):
    """L1: the descriptors a question names. `scopes` and `exclude_sources` come from the caller's principal."""
    return index.search(question, scopes, vector=vector, kinds=kinds, exclude_sources=exclude_sources, limit=limit,
                        fusion=fusion)


# ---------------------------------------------------------------- L4 and L5

def closure(candidates, model):
    """{"added": [{id, why, for}], "missing": [ids]}: the declared needs of the found descriptors. A metric adds its
    date field and required filters; an ontology relationship adds its mapped fields and its entity types; a declared
    join between two tables the result reads adds both key columns."""
    added, missing = {}, []

    def add(ident, why, owner):
        if ":definition:" in ident and ident not in model["ids"]:
            missing.append(ident)
        else:
            added.setdefault(ident, {"id": ident, "why": why, "for": owner})
    for c in candidates:
        metric = model["metrics"].get(c["id"], {})
        for dep in c.get("depends_on") or ():
            why = ("date field" if dep == metric.get("date") else "required filter" if dep in metric.get("filters", ())
                   else "entity type" if ":ontology:" in dep else "depends on")
            add(dep, why, c["id"])
        if c.get("kind") == "relationship":
            for ident in c.get("resolves_to") or ():
                add(ident, "mapped field", c["id"])
    tables = {model["tables"].get(i) or model["metrics"].get(i, {}).get("table")
              for i in [*(c["id"] for c in candidates), *(r for c in candidates for r in c.get("resolves_to") or ()), *added]}
    tables.discard(None)
    for a, a_cols, b, b_cols in model["joins"]:
        if a in tables and b in tables and a != b:
            for t, cols in ((a, a_cols), (b, b_cols)):
                for col in cols:
                    if (t, col) in model["fields"]:
                        add(model["fields"][t, col], "join key", f"{a}->{b}")
    return {"added": list(added.values()), "missing": list(dict.fromkeys(missing))}


def decide(candidates, closure=None, *, floor=None, margin=None):
    """L5. abstain: a declared need is missing, or no usable candidate is stated word for word or meant (similarity at
    or above the floor). clarify: another usable candidate states the same name as the first, or (when the first is
    not stated) means nearly the same (within the margin), and the two resolve to different definitions; both labels
    are offered and nothing is queried. proceed: otherwise, with the first usable candidate."""
    floor = FLOOR if floor is None else floor
    margin = MARGIN if margin is None else margin
    if closure and closure.get("missing"):
        return {"action": "abstain", "reason": "A definition it needs is missing from the model: "
                + ", ".join(closure["missing"]) + "."}
    usable = [c for c in candidates if c.get("status") not in UNUSABLE and c.get("resolves_to")]
    strong = [c for c in usable if c.get("stated") or (c.get("similarity") or -1) >= floor]
    if not strong:
        return {"action": "abstain", "reason": "No metric, field, value or concept of this data matches the question."}
    top = strong[0]
    label = lambda c: c.get("label_en") or c.get("label_zh") or c["id"]   # noqa: E731

    def different(c):
        a, b = set(top["resolves_to"]) | {top["id"]}, set(c["resolves_to"]) | {c["id"]}
        return not (a & b)
    for c in strong[1:]:
        if not different(c):
            continue
        if top.get("stated") and c.get("stated") == top["stated"] or not top.get("stated") and not c.get("stated") and \
                (top.get("similarity") or 0) - (c.get("similarity") or 0) < margin:
            return {"action": "clarify", "options": [label(top), label(c)], "candidates": [top["id"], c["id"]],
                    "reason": f"Two definitions fit equally well: {label(top)} and {label(c)}."}
    return {"action": "proceed", "chosen": top}


# ---------------------------------------------------------------- L2 helpers: Output A and B as signals

LIVE = lambda link: link.get("status") not in ("rejected", "degraded")   # noqa: E731


def passage_labels(dataset, links, concepts):
    """{chunk id: sorted labels}. Labels: the definition of each Output A link that is not rejected, and for each
    approved catalog concept its id ("<dataset>:concept:<id>") and its definitions on each of its evidence passages.
    A rejected link is never a label."""
    labels = {}
    for k in links:
        if k.get("dataset") == dataset and LIVE(k) and k.get("definition_id") and k.get("relation") != "none":
            labels.setdefault(k["chunk_id"], set()).add(k["definition_id"])
    for c in concepts:
        if c.get("status") != "corrected":
            continue
        evidence = c.get("evidence") or {}
        chunks = [r.get("chunkId") for r in evidence.get("refs") or () if isinstance(r, dict)] + list(evidence.get("chunks") or ())
        names = {f"{dataset}:concept:{c['id']}"} | {k["definition_id"] for k in c.get("links") or ()
                                                     if k.get("definition_id") and k.get("status") != "rejected"}
        for chunk in filter(None, chunks):
            labels.setdefault(chunk, set()).update(names)
    return {chunk: sorted(v) for chunk, v in labels.items()}


def label_texts(labels, rows):
    """{chunk id: names} (L2 c): the labels and synonyms, both languages, of the approved descriptors a passage is
    labelled with. Reference (ontology) rows never add a name."""
    names = {r["id"]: [r["label_en"], r["label_zh"], *r["synonyms"]] for r in rows if r["status"] not in UNUSABLE}
    out = {}
    for chunk, ids in labels.items():
        text = " | ".join(dict.fromkeys(n for i in ids for n in names.get(i, ()) if n))
        if text:
            out[chunk] = text
    return out


def approved_link_counts(dataset, links):
    """{definition id: links that are not rejected} (L2 e)."""
    out = {}
    for k in links:
        if k.get("dataset") == dataset and LIVE(k) and k.get("definition_id") and k.get("relation") != "none":
            out[k["definition_id"]] = out.get(k["definition_id"], 0) + 1
    return out


_SURFACE = re.compile(r"^\s*(?:#+\s*)?([^:：\n|]{2,60}?)\s*[:：]")


def synonym_proposals(links, texts, rows):
    """L2 f, for a reviewer only: the label a linked passage writes before its value ("Label: value"), when that label
    is not yet a name of the linked definition. Nothing is added to any descriptor."""
    names = {r["id"]: {n.casefold().strip() for n in (r["label_en"], r["label_zh"], *r["synonyms"]) if n} for r in rows}
    seen = {}
    for k in links:
        if not LIVE(k) or not k.get("definition_id") or k["definition_id"] not in names:
            continue
        m = _SURFACE.match(texts.get(k.get("chunk_id")) or "")
        surface = m and " ".join(m[1].strip(" *`_").split())
        if surface and surface.casefold() not in names[k["definition_id"]] and not re.fullmatch(r"[\d\W]+", surface):
            item = seen.setdefault((k["definition_id"], surface), {"descriptor": k["definition_id"], "surface": surface,
                                                                    "passages": []})
            item["passages"].append(k["chunk_id"])
    return sorted(seen.values(), key=lambda p: (p["descriptor"], p["surface"]))
