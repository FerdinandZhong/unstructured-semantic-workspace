"""Attribute paths of one entity type: what a record lookup may read (docs/plans/2026-12-01-v2-ask-ontology-lookup.md,
task A2).

Pure: reads the given foundation (`foundation.Foundation`), the semantic model's definitions as the store returns them
(the `defs` that `metric_sql` reads) and, optionally, a release's ontology. No file, database or model call.

An attribute path is a value relationship of the entity type (`a`), or one or two links followed by a value
relationship (`l.a`, `l.m.a`). Every link hop must be one many-to-one relationship the semantic model declares, ending
on the whole primary key of the target (`metric_sql._declared_join`), on the columns the ontology's link maps: the
ontology never adds a join the model lacks. A mapped expression is a column or a CAST of one column to a date; any
other expression is refused as a computed mapping, never guessed. Each refusal is listed with its reason.
"""
import re

from .foundation import Foundation, _expressions
from .metric_sql import ClarificationNeeded, _declared_join, _model_columns

DEPTH = 2                                   # links followed before the last value relationship
LINKS = ("ManyToOne", "OneToOne")           # ontology multiplicities a link may have to be followed
_COLUMN = re.compile(r"^\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*$")
_TO_DATE = re.compile(r"^\s*CAST\s*\(\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s+AS\s+DATE\s*\)\s*$", re.I)
COMPUTED = "computed mapping"
# the reason codes of a refusal: what a person may be told (each has a fixed sentence in `ask_agent.tools`)
CODES = ("no_table", "not_relationship", "computed", "other_table", "not_column", "not_many_to_one", "target_no_table",
         "cycle", "no_join", "depth")


def _field(expression):
    """(table, column, cast) of a plain column or a CAST of one column to a date; None for any other expression."""
    m = _COLUMN.match(expression or "")
    if m:
        return m[1], m[2], None
    m = _TO_DATE.match(expression or "")
    return (m[1], m[2], "DATE") if m else None


def _nodes(cm):
    """[(relationship, mapping node)] of a concept mapping: its identity referents, then its link_mapping children."""
    out = [(r.get("relationship"), r) for r in ((cm.get("object_mappings") or [{}])[0].get("referent_mappings") or [])]
    return out + [(ch.get("relationship"), ch.get("object_mapping") or {}) for lm in cm.get("link_mappings") or []
                  for ch in lm.get("children") or []]


def with_release(foundation, released):
    """The given foundation with the entity types a release added that the release's model mapping maps to a table.
    An added type without a concept mapping (a document-only type) is left out."""
    onto, mapping = (released or {}).get("ontology") or {}, (released or {}).get("model_mapping") or {}
    cms = {}
    for cm in mapping.get("concept_mappings") or []:
        cms.setdefault(cm.get("concept"), cm)
    added = [c for c in onto.get("ontology") or [] if c.get("type") == "EntityType"
             and c.get("concept") not in foundation.entities and c.get("concept") in cms]
    if not added:
        return foundation
    return Foundation({**foundation.ontology, "ontology": [*(foundation.ontology.get("ontology") or []), *added]},
                      {**foundation.mapping, "concept_mappings": [*(foundation.mapping.get("concept_mappings") or []),
                                                                   *(cms[c["concept"]] for c in added)]})


def paths(foundation, defs, entity, released=None):
    """{"entity", "table", "identity": [fields], "attributes": {path: {...}}, "refused": [{path, code, reason}]} of one
    entity type. An attribute: {"path", "entity" (the type that holds the value), "field" ("Table.Column"), "cast"
    ("DATE" or None), "expression" (as mapped), "joins": [[from table, to table, [[from column, to column], ...]], ...]}.
    A refusal has one code of CODES (what a person may be told) and the full reason (names tables; for the trace)."""
    if released:
        foundation = with_release(foundation, released)
    model = {"datasets": [d.get("source_metadata") or {} for d in defs if d.get("kind") == "dataset"]}
    home = {e: foundation.home(e, model) for e in foundation.bound}
    table = home.get(entity)
    out = {"entity": entity, "table": table, "attributes": {}, "refused": [],
           "identity": list(foundation.bound[entity]["identity"]) if table else []}
    if table is None:
        out["refused"].append({"path": entity, "code": "no_table", "reason": "no table mapping: the model mapping maps "
                               "this entity type to no table whose primary key holds its identity"})
        return out
    columns = _model_columns(defs)
    cms = {}
    for cm in foundation.mapping.get("concept_mappings") or []:
        cms.setdefault(cm.get("concept"), cm)

    def walk(e, tbl, prefix, joins, tables):
        rels, seen = foundation.entities[e]["rels"], set()
        for rn, node in _nodes(cms[e]):
            if rn in seen:
                continue
            seen.add(rn)
            path = prefix + rn

            def refuse(code, reason, path=path):
                out["refused"].append({"path": path, "code": code, "reason": reason})
            if rn not in rels:
                refuse("not_relationship", "not a relationship of the entity type in the ontology")
                continue
            if "referent_mappings" not in node:
                found = _field(node.get("expression"))
                if found is None:
                    refuse("computed", COMPUTED)
                elif found[0].lower() != tbl.lower():
                    refuse("other_table", f"the mapped field {found[0]}.{found[1]} is not in the table of the entity type ({tbl})")
                elif found[1].lower() not in columns.get(tbl.lower(), set()):
                    refuse("not_column", f"{found[0]}.{found[1]} is not a stored column of the semantic model (a derived field or none)")
                else:
                    out["attributes"][path] = {"path": path, "entity": e, "field": f"{found[0]}.{found[1]}",
                                               "cast": found[2], "expression": node["expression"], "joins": joins}
                if found is None or rels[rn]["target"] not in foundation.entities:
                    continue
                # a key column that the ontology calls a link (an identity part such as `vendor`): its raw value is
                # offered above and the link is followed below, like any other link
            if len(joins) >= DEPTH:
                refuse("depth", f"the path is longer than {'two' if DEPTH == 2 else DEPTH} links")
            else:
                link(rels[rn], node, tbl, path, joins, tables, refuse)

    def link(rel, node, tbl, path, joins, tables, refuse):
        target = rel["target"]
        keys = [_field(x) for x in _expressions(node)]
        to = home.get(target)
        if rel.get("multiplicity") not in LINKS:
            return refuse("not_many_to_one", f"the ontology does not state this link as many-to-one ({rel.get('multiplicity')})")
        if not keys or any(k is None or k[2] for k in keys):
            return refuse("computed", COMPUTED)
        if any(k[0].lower() != tbl.lower() for k in keys):
            return refuse("other_table", f"the link's key is not in the table of the entity type ({tbl})")
        if to is None:
            return refuse("target_no_table", f"{target} has no table mapping")
        if to.lower() in tables:
            return refuse("cycle", f"the link returns to {to}, a table already on the path")
        try:
            pairs = _declared_join(tbl, to, defs)
        except (ClarificationNeeded, ValueError) as err:
            return refuse("no_join", str(err))
        declared = {(a.lower(), b.lower()) for a, b in pairs}
        ident = [f.split(".", 1)[1].lower() for f in foundation.bound[target]["identity"]]
        if len(keys) != len(ident) or any((k[1].lower(), i) not in declared for k, i in zip(keys, ident)):
            return refuse("no_join", f"the model declares the join from {tbl} to {to} on other columns than the ontology's link maps")
        walk(target, to, path + ".", [*joins, [tbl, to, [[a, b] for a, b in pairs]]], tables | {to.lower()})

    walk(entity, table, "", [], {table.lower()})
    return out
