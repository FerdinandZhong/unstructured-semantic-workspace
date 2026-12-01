#!/usr/bin/env python3
"""Consistency check of the hand-written reference ontology (task T3.1). Standard library plus PyYAML.

Checks: every YAML parses; every concept named by a role, extends, identify_by, mapping or synonym exists;
every mapping expression names a Dataset.Field of the semantic model; the evidence mapping and its worked
examples fit the ontology; the proposed model overlay names only existing datasets, fields and metrics.
This is not the official OSSIE validator (task T3.2 runs that). Exit code 1 on any error.
Run: python check_reference.py
"""
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
PREFIX = "manufacturing"
MODEL = HERE.parent / "semantics" / "manufacturing.ossie.yaml"
BUILTIN = {"String", "Integer", "Decimal", "Boolean", "Date"}
BASE = {"Integer": int, "Decimal": float}
FIELD_REF = re.compile(r"\b([A-Z][A-Za-z]*_[A-Za-z]+)\.([A-Za-z]+)\b")
CJK = re.compile(r"[一-鿿]")

errors = []


def err(msg):
    errors.append(msg)


def load(name):
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8"))


onto = load(f"{PREFIX}_ontology.yaml")
mmap = load(f"{PREFIX}_model.mapping.yaml")
emap = load(f"{PREFIX}_evidence.mapping.yaml")
overlay = load("model_overlay.proposed.yaml")
# Applied items (task T3.1c, 26 November 2026) must be in the model; open items must not be.
PART_A_APPLIED = "Status: applied" in (HERE / "model_overlay.proposed.yaml").read_text(encoding="utf-8")
model = yaml.safe_load(MODEL.read_text(encoding="utf-8"))

# ---------------- ontology ----------------
concepts = {}
for c in onto["ontology"]:
    if c["concept"] in concepts:
        err(f"duplicate concept {c['concept']}")
    concepts[c["concept"]] = c
known = set(concepts) | BUILTIN


def rels_of(name):
    """Relationships of a concept, inherited ones included."""
    c = concepts.get(name, {})
    out = {r["name"]: r for r in c.get("relationships", [])}
    for parent in c.get("extends", []):
        if parent in concepts:
            out = {**rels_of(parent), **out}
    return out


def base_type(name):
    """Built-in type a value type reduces to."""
    while name not in BUILTIN:
        ext = concepts.get(name, {}).get("extends") or []
        if not ext:
            return None
        name = ext[0]
    return name


def rel_ref(ref):
    """'Concept.rel' -> relationship dict or None."""
    concept, _, rel = ref.partition(".")
    return rels_of(concept).get(rel)


rule_count = 0
for name, c in concepts.items():
    if c.get("type") not in ("EntityType", "ValueType"):
        err(f"{name}: type must be EntityType or ValueType")
    for parent in c.get("extends", []):
        if parent not in known:
            err(f"{name}: extends unknown concept {parent}")
    rels = rels_of(name)
    for key in c.get("identify_by", []):
        if key not in rels:
            err(f"{name}: identify_by {key} is not a relationship of {name}")
    if c.get("type") == "EntityType" and not c.get("identify_by") and not c.get("extends"):
        err(f"{name}: entity type without identify_by")
    names = [r["name"] for r in c.get("relationships", [])]
    for dup in {n for n in names if names.count(n) > 1}:
        err(f"{name}: duplicate relationship {dup}")
    rules = list(c.get("derived_by", []))
    for r in c.get("relationships", []):
        for role in r.get("roles", []):
            if role["concept"] not in known:
                err(f"{name}.{r['name']}: role concept {role['concept']} unknown")
        if r.get("multiplicity") not in ("OneToOne", "ManyToOne", "OneToMany", "ManyToMany"):
            err(f"{name}.{r['name']}: bad multiplicity {r.get('multiplicity')}")
        for v in r.get("verbalizes", []):
            for ph in re.findall(r"\{(\w+)\}", v):
                if ph not in (name, *[x["concept"] for x in r["roles"]]):
                    err(f"{name}.{r['name']}: verbalizes placeholder {{{ph}}} is neither the concept nor a role")
        rules += r.get("derived_by", [])
    for rule in rules:
        rule_count += 1
        for ref in re.findall(r"\b([A-Z]\w*\.[a-z_]+)\b", rule):
            if not rel_ref(ref):
                err(f"{name}: derived_by names unknown relationship {ref}")

ctx = onto.get("ai_context") or {}
syn = Counter()
for key, terms in (ctx.get("concept_synonyms") or {}).items():
    if key not in concepts:
        err(f"concept_synonyms: unknown concept {key}")
    syn.update("zh" if CJK.search(t) else "en" for t in terms)
for key, terms in (ctx.get("relationship_synonyms") or {}).items():
    if not rel_ref(key):
        err(f"relationship_synonyms: unknown relationship {key}")
    syn.update("zh" if CJK.search(t) else "en" for t in terms)
for key, values in (ctx.get("value_synonyms") or {}).items():
    if concepts.get(key, {}).get("type") != "ValueType":
        err(f"value_synonyms: {key} is not a value type")
    for terms in values.values():
        syn.update("zh" if CJK.search(t) else "en" for t in terms)

# ---------------- semantic model ----------------
fields = {(d["name"], f["name"]): f for d in model["datasets"] for f in d["fields"]}
datasets = {d["name"] for d in model["datasets"]}
metrics = {m["name"] for m in model.get("metrics", [])}


def check_expr(where, expr):
    refs = FIELD_REF.findall(str(expr))
    if not refs:
        err(f"{where}: expression names no Dataset.Field: {expr}")
    for ds, f in refs:
        if (ds, f) not in fields:
            err(f"{where}: {ds}.{f} is not a field of the model")
    return refs


# ---------------- model mapping ----------------
if mmap["ontology_ref"]["name"] != onto["name"]:
    err("model mapping: ontology_ref.name differs from the ontology name")
if mmap["semantic_model_ref"]["name"] != model["name"]:
    err("model mapping: semantic_model_ref.name differs from the model name")
mapped_fields, mapped_rels = set(), set()


def check_object(where, concept, om):
    for ref in om.get("referent_mappings", []):
        if ref["relationship"] not in concepts.get(concept, {}).get("identify_by", []):
            err(f"{where}: {ref['relationship']} is not in identify_by of {concept}")
        mapped_fields.update(check_expr(where, ref["expression"]))
    if om.get("expression"):
        mapped_fields.update(check_expr(where, om["expression"]))


for cm in mmap["concept_mappings"]:
    concept = cm["concept"]
    if concept not in concepts:
        err(f"model mapping: unknown concept {concept}")
        continue
    for om in cm.get("object_mappings", []):
        check_object(f"{concept} object", concept, om)
    for lm in cm.get("link_mappings", []):
        check_object(f"{concept} link", concept, lm["object_mapping"])
        for ch in lm.get("children", []):
            rel = rels_of(concept).get(ch["relationship"])
            where = f"{concept}.{ch['relationship']}"
            if not rel:
                err(f"model mapping: {where} is not a relationship")
                continue
            target = ch["object_mapping"].get("concept")
            if target != rel["roles"][0]["concept"]:
                err(f"model mapping: {where} maps to {target}, the ontology role is {rel['roles'][0]['concept']}")
            check_object(where, target, ch["object_mapping"])
            mapped_rels.add(where)

# ---------------- evidence mapping ----------------
units = {spelling: canon for canon, spellings in emap["units"].items() for spelling in spellings}
ev = {}
for e in emap["evidence_mappings"]:
    rel = rel_ref(e["relationship"])
    if not rel:
        err(f"evidence mapping: unknown relationship {e['relationship']}")
        continue
    ev[e["relationship"]] = e
    if e["value_type"] != rel["roles"][0]["concept"]:
        err(f"evidence mapping: {e['relationship']} value_type {e['value_type']} differs from the role concept")
    if e.get("unit") is not None and e["unit"] not in emap["units"]:
        err(f"evidence mapping: {e['relationship']} unit {e['unit']} not in units")
    if not e.get("labels") or not e.get("forms"):
        err(f"evidence mapping: {e['relationship']} needs labels and forms")
    if e.get("compare_with") and e["compare_with"] not in mapped_rels:
        err(f"evidence mapping: compare_with {e['compare_with']} has no model mapping")
for concept, rule in emap["entities"].items():
    if concept not in concepts:
        err(f"evidence entities: unknown concept {concept}")
        continue
    for k in rule.get("key", []):
        if k["relationship"] not in concepts[concept].get("identify_by", []):
            err(f"evidence entities: {concept} key {k['relationship']} is not in identify_by")
    for r in rule.get("resolve", []):
        if r["relationship"] not in rels_of(concept):
            err(f"evidence entities: {concept}.{r['relationship']} unknown")
        if not rel_ref(r["via"]):
            err(f"evidence entities: via {r['via']} unknown")
    if rule.get("amendment_target") and rule["amendment_target"] not in rels_of(concept):
        err(f"evidence entities: amendment_target {rule['amendment_target']} unknown")


def check_link(link):
    """The five checks of the evidence mapping header. Returns a list of failures."""
    fails = []
    e = ev.get(link["relationship"])
    if not e:
        return ["relationship not in evidence_mappings"]
    base = base_type(e["value_type"])
    value = str(link["value"])
    if base == "Date":
        if not re.fullmatch(r"\d{4}年\d{1,2}月\d{1,2}日|\d{4}-\d\d-\d\d", value):
            fails.append(f"value {value} is not a date")
    elif base in BASE:
        try:
            BASE[base](value.replace(",", ""))
        except ValueError:
            fails.append(f"value {value} is not {base}")
    if (units.get(link["unit"]) if link.get("unit") else None) != e.get("unit"):
        fails.append(f"unit {link.get('unit')} does not normalise to {e.get('unit')}")
    owner = link["relationship"].split(".")[0]
    for key in concepts[owner]["identify_by"]:
        if key not in link["entity_key"]:
            fails.append(f"entity_key lacks {key}")
    if link.get("label") not in e["labels"]:
        fails.append(f"label {link.get('label')} not in labels")
    return fails


for ex in emap.get("examples", []):
    for f in check_link(ex):
        err(f"evidence example {ex['relationship']}: {f}")
bad = check_link({"relationship": "ContractLine.unit_price", "value": "12 months", "unit": "个月",
                  "entity_key": {"in_contract": "MFG-ZH-01"}, "label": "单价"})
if len(bad) != 3:  # self-test: a wrong value, unit and entity key must each fail
    err(f"check_link self-test expected 3 failures, got {bad}")

# ---------------- proposed model overlay ----------------
for ds in overlay.get("datasets", {}):
    if ds not in datasets:
        err(f"overlay datasets: unknown dataset {ds}")
for ref in overlay.get("fields", {}):
    if tuple(ref.split(".")) not in fields:
        err(f"overlay fields: unknown field {ref}")
for m in overlay.get("metrics", {}):
    if m not in metrics:
        err(f"overlay metrics: unknown metric {m}")
for ds, keys in overlay.get("unique_keys", {}).items():
    for key in keys:
        for col in key:
            if (ds, col) not in fields:
                err(f"overlay unique_keys: unknown field {ds}.{col}")
for ds, extra in overlay.get("extra_fields", {}).items():
    if ds not in datasets:
        err(f"overlay extra_fields: unknown dataset {ds}")
    for f in extra:
        if ((ds, f["name"]) in fields) != PART_A_APPLIED:
            err(f"overlay extra_fields: {ds}.{f['name']} " + ("missing from the model" if PART_A_APPLIED else "already exists"))
        for d in f["expression"]["dialects"]:
            for col in re.findall(r"\b([A-Z][A-Za-z]+)\b", d["expression"]):
                if col not in ("CASE", "WHEN", "THEN", "ELSE", "END") and (ds, col) not in fields:
                    err(f"overlay extra_fields: {ds}.{f['name']} uses unknown column {col}")
for m in overlay.get("new_metrics", []):
    if (m["name"] in metrics) != PART_A_APPLIED:
        err(f"overlay new_metrics: {m['name']} " + ("missing from the model" if PART_A_APPLIED else "already exists"))
    for d in m["expression"]["dialects"]:
        check_expr(f"overlay new metric {m['name']}", d["expression"])
for item in overlay.get("approval_required", []):
    kind, _, rest = item["target"].partition(" ")
    names = item.get("fields") or [n.strip() for n in rest.replace(" and ", ",").split(",")]
    for n in names:
        if kind == "metric" or kind == "metrics":
            ok = n in metrics
        else:
            ok = tuple(n.split(".")) in fields
        if not ok:
            err(f"overlay approval {item['id']}: unknown target {n}")
    for d in [item.get("to")] if item.get("change") == "expression" else []:
        check_expr(f"overlay approval {item['id']}", d)
    if item["id"] == "B5":
        applied = str(item.get("status", "")).startswith("applied")
        for n in item["fields"]:
            if (fields.get(tuple(n.split(".")), {}).get("dimension") is None) != applied:
                err(f"overlay approval B5: {n} " + ("still has a dimension block" if applied else "has no dimension block to remove"))

# ---------------- report ----------------
entity = sum(c["type"] == "EntityType" for c in concepts.values())
value = sum(c["type"] == "ValueType" for c in concepts.values())
nrels = sum(len(c.get("relationships", [])) for c in concepts.values())
used = {d for d, _ in mapped_fields}
print(f"ontology: {entity} entity types, {value} value types, {nrels} relationships, {rule_count} derived_by rules")
print(f"synonyms: {syn['en']} English, {syn['zh']} Chinese")
print(f"model mapping: {len(mapped_rels)} relationships mapped, {len(mapped_fields)} distinct model fields, "
      f"{len(used)} of {len(datasets)} datasets")
print(f"evidence mapping: {len(ev)} relationships, {len(emap.get('examples', []))} worked examples")
print(f"overlay: {len(overlay.get('datasets', {}))} datasets, {len(overlay.get('fields', {}))} fields, "
      f"{len(overlay.get('metrics', {}))} metrics with Chinese synonyms; {len(overlay.get('new_metrics', []))} new metrics; "
      f"{len(overlay.get('approval_required', []))} items need approval")
print("datasets no ontology element uses: " + ", ".join(sorted(datasets - used)))
if errors:
    print(f"\nFAILED with {len(errors)} error(s):")
    for e in errors:
        print("  " + e)
    sys.exit(1)
print("\nPASSED")
