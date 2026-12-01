#!/usr/bin/env python3
"""Consistency check of the hand-written Finance reference ontology (task T3.1). Standard library plus PyYAML.

Same checks as demo_data/manufacturing/ontology/check_reference.py: every YAML parses; every concept named by a
role, extends, identify_by, rule, mapping or synonym exists; every mapping expression names a Dataset.Field of
the semantic model; every identify_by names a relationship of its concept; the evidence mapping and its worked
examples fit the ontology; the proposed overlay names only existing datasets, fields and metrics.
This is not the official OSSIE validator (task T3.2 runs that). Exit code 1 on any error.
Run: .venv-v2/bin/python demo_data/finance/ontology/check_reference.py
"""
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
PREFIX = "finance"
MODEL = HERE.parent / "finance.ossie.yaml"
SEM_OVERLAY = HERE.parent / "semantics_overlay.yaml"
BUILTIN = {"String", "Integer", "Decimal", "Boolean", "Date"}
BASE = {"Integer": int, "Decimal": float}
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
sem_overlay = yaml.safe_load(SEM_OVERLAY.read_text(encoding="utf-8"))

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
    while name not in BUILTIN:
        ext = concepts.get(name, {}).get("extends") or []
        if not ext:
            return None
        name = ext[0]
    return name


def rel_ref(ref):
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
    names = [r["name"] for r in c.get("relationships", [])]
    for dup in {n for n in names if names.count(n) > 1}:
        err(f"{name}: duplicate relationship {dup}")
    for req in c.get("requires", []):
        for subject in re.findall(r"\b(\w+) ==", req):
            if subject != name:
                err(f"{name}: requires tests {subject}, not the value type itself")
    rules = list(c.get("derived_by", []))
    for r in c.get("relationships", []):
        for role in r.get("roles", []):
            if role["concept"] not in known:
                err(f"{name}.{r['name']}: role concept {role['concept']} unknown")
        if r.get("multiplicity") not in (None, "OneToOne", "ManyToOne"):   # the official schema: optional, these two values only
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
            elif ref.split(".")[0] not in (name, *c.get("extends", [])):
                err(f"{name}: derived_by {ref} is not on {name} or a parent")

ctx = onto.get("ai_context") or {}
syn = Counter()


def lang(terms):
    syn.update("zh" if CJK.search(t) else "en" for t in terms)


for key, terms in (ctx.get("concept_synonyms") or {}).items():
    if key not in concepts:
        err(f"concept_synonyms: unknown concept {key}")
    lang(terms)
for key, terms in (ctx.get("relationship_synonyms") or {}).items():
    if not rel_ref(key):
        err(f"relationship_synonyms: unknown relationship {key}")
    lang(terms)
for key, values in (ctx.get("value_synonyms") or {}).items():
    c = concepts.get(key, {})
    if c.get("type") != "ValueType":
        err(f"value_synonyms: {key} is not a value type")
    allowed = {v for req in c.get("requires", []) for v in re.findall(r"== '([^']*)'", req)}
    for value, terms in values.items():
        if allowed and str(value) not in allowed:
            err(f"value_synonyms: {key} value {value} violates requires")
        lang(terms)
seen = {}
for key, values in (ctx.get("value_synonyms") or {}).items():
    for value, terms in values.items():
        for t in terms:
            if seen.setdefault(t.lower(), (key, value)) != (key, value):
                err(f"value_synonyms: '{t}' names both {seen[t.lower()]} and {(key, value)}")

# ---------------- semantic model ----------------
fields = {(d["name"], f["name"]): f for d in model["datasets"] for f in d["fields"]}
datasets = {d["name"] for d in model["datasets"]}
metrics = {m["name"] for m in model.get("metrics", [])}
FIELD_REF = re.compile(r"\b(" + "|".join(sorted(datasets, key=len, reverse=True)) + r")\.([A-Za-z]+)\b")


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
        mapped_rels.add(f"{concept}.{ref['relationship']}")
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
identity_rels = set()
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
        for via in r["via"] if isinstance(r["via"], list) else [r["via"]]:
            if not rel_ref(via):
                err(f"evidence entities: via {via} unknown")
        if r.get("identity"):
            identity_rels.add(f"{concept}.{r['relationship']}")
# An identity relationship must never be filled by the model mapping: only approved links fill it.
for ref in identity_rels & mapped_rels:
    err(f"identity relationship {ref} has a model mapping")


def check_link(link):
    """The five checks of the evidence mapping header. Returns a list of failures."""
    fails = []
    e = ev.get(link["relationship"])
    if not e:
        return ["relationship not in evidence_mappings"]
    base = base_type(e["value_type"])
    value = str(link["value"])
    if base == "Date":
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
            fails.append(f"value {value} is not a date")
    elif base in BASE:
        try:
            BASE[base](value.replace(",", ""))
        except ValueError:
            fails.append(f"value {value} is not {base}")
    if (units.get(link["unit"]) if link.get("unit") else None) != e.get("unit"):
        fails.append(f"unit {link.get('unit')} does not normalise to {e.get('unit')}")
    owner = link["relationship"].split(".")[0]
    for key in concepts[owner].get("identify_by", []):
        if key not in link["entity_key"]:
            fails.append(f"entity_key lacks {key}")
    if link.get("label") not in e["labels"]:
        fails.append(f"label {link.get('label')} not in labels")
    return fails


for ex in emap.get("examples", []):
    for f in check_link(ex):
        err(f"evidence example {ex['relationship']}: {f}")
bad = check_link({"relationship": "Commitment.threshold_amount", "value": "12 months", "unit": "months",
                  "entity_key": {"stated_in": "FIN-001"}, "label": "at least"})
if len(bad) != 3:  # self-test: a wrong value, unit and entity key must each fail
    err(f"check_link self-test expected 3 failures, got {bad}")
nounit = check_link({"relationship": "Commitment.per_transaction_above", "value": "50,000", "unit": None,
                     "entity_key": {"stated_in": "FIN-001", "clause": "4.2"}, "label": "transactions above"})
if len(nounit) != 1:  # FIN-001 4.2 states no currency: flagged, never guessed
    err(f"check_link self-test: missing currency must be flagged, got {nounit}")

# ---------------- proposed model overlay ----------------
for ds in overlay.get("datasets", {}):
    if ds not in datasets:
        err(f"overlay datasets: unknown dataset {ds}")
for section in ("fields", "fields_en"):
    for ref in overlay.get(section, {}):
        if tuple(ref.split(".")) not in fields:
            err(f"overlay {section}: unknown field {ref}")
for m in overlay.get("metrics", {}):
    if m not in metrics:
        err(f"overlay metrics: unknown metric {m}")
for m in overlay.get("new_metrics", []):
    if (m["name"] in metrics) != PART_A_APPLIED:
        err(f"overlay new_metrics: {m['name']} " + ("missing from the model" if PART_A_APPLIED else "already exists"))
    for d in m["expression"]["dialects"]:
        for ds, _ in check_expr(f"overlay new metric {m['name']}", d["expression"]):
            for col in m.get("required_filters", {}):
                if (ds, col) not in fields:
                    err(f"overlay new metric {m['name']}: filter {ds}.{col} unknown")
overlay_concepts = {c["id"] for c in sem_overlay.get("concepts", [])}
for item in overlay.get("approval_required", []):
    kind, _, rest = item["target"].partition(" ")
    names = item.get("fields") or [n.strip() for n in rest.replace(" and ", ",").split(",")]
    for n in names:
        if kind in ("metric", "metrics"):
            ok = n in metrics
        elif kind == "field":
            ok = tuple(n.split(".")) in fields
        elif kind == "overlay":
            ok = n.split()[-1] in overlay_concepts
        elif kind == "new":
            ok = (n.split()[-1] in metrics) == str(item.get("status", "")).startswith("applied")
        else:
            ok = tuple(n.split(".")) in fields
        if not ok:
            err(f"overlay approval {item['id']}: unknown target {n}")
    if item.get("change") == "expression" or kind == "new":
        check_expr(f"overlay approval {item['id']}", item["to"])
    if item["id"] == "B5":
        applied = str(item.get("status", "")).startswith("applied")
        for n in item["fields"]:
            if (fields.get(tuple(n.split(".")), {}).get("dimension") is None) != applied:
                err(f"overlay approval B5: {n} " + ("still has a dimension block" if applied else "has no dimension block to remove"))
    for d in item.get("to") if isinstance(item.get("to"), list) else []:
        if ("Customers", d) not in fields:
            err(f"overlay approval {item['id']}: Customers.{d} unknown")

# ---------------- report ----------------
entity = sum(c["type"] == "EntityType" for c in concepts.values())
value = sum(c["type"] == "ValueType" for c in concepts.values())
nrels = sum(len(c.get("relationships", [])) for c in concepts.values())
used = {d for d, _ in mapped_fields}
ov_syn = Counter()
for section in ("datasets", "fields", "metrics", "fields_en"):
    for terms in overlay.get(section, {}).values():
        ov_syn.update("zh" if CJK.search(t) else "en" for t in terms)
print(f"ontology: {entity} entity types, {value} value types, {nrels} relationships, {rule_count} derived_by rules")
print(f"ontology synonyms: {syn['en']} English, {syn['zh']} Chinese")
print(f"model mapping: {len(mapped_rels)} relationships mapped, {len(mapped_fields)} distinct model fields, "
      f"{len(used)} of {len(datasets)} datasets")
print(f"evidence mapping: {len(ev)} relationships, {len(identity_rels)} identity links (approval only), "
      f"{len(emap.get('examples', []))} worked examples")
print(f"overlay part A: {len(overlay.get('datasets', {}))} datasets, {len(overlay.get('fields', {}))} fields, "
      f"{len(overlay.get('metrics', {}))} metrics with Chinese synonyms ({ov_syn['zh']} terms); "
      f"{len(overlay.get('fields_en', {}))} fields with English synonyms; model instructions; "
      f"{len(overlay.get('new_metrics', []))} new metrics")
print(f"overlay part B: {len(overlay.get('approval_required', []))} items need approval")
print("datasets no ontology element uses: " + (", ".join(sorted(datasets - used)) or "none"))
unmapped = sorted(f"{d}.{f}" for d, f in fields if (d, f) not in mapped_fields)
print(f"model fields not mapped ({len(unmapped)}): " + ", ".join(unmapped))
if errors:
    print(f"\nFAILED with {len(errors)} error(s):")
    for e in errors:
        print("  " + e)
    sys.exit(1)
print("\nPASSED")
