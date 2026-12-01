"""Score a produced ontology against a hand-written reference (task T3.4). Matching is by structure: the model fields
that the mappings name. Names are never compared. The reference is a review candidate, not ground truth.

    .venv-v2/bin/python -B -m semantic_pipeline_v2.ontology_score --reference DIR --dataset manufacturing RUN_DIR...

Metrics, fixed before the comparison runs:
  entity_recall, entity_precision  Table-side entity types (those the model mapping maps), matched one to one. A pair
        shares a dataset of its identity fields. Pairs are taken greedily by the Jaccard overlap of all their mapped
        fields (identity and children), highest first, overlap above 0.
  identity_recall    Matched reference entity types whose identity field set is equal, over all reference ones.
  field_right_share  Of the produced mapped children whose field set the reference also maps: the share whose owner is
        the matched counterpart and whose target agrees (both a value, or the matched counterpart entity type).
  field_recall       Reference mapped children that some produced child gets right, over all reference children.
  document_recall    Reference evidence relationships that have a catalog concept (coverage.md) and whose concept is
        the concept of a produced evidence row.
  synonym_term_recall {en, zh}       Reference synonym terms (lowercase) found among the produced terms.
  synonym_element_coverage {en, zh}  Produced entity types and relationships with at least one term in the language.
  stability (over runs)  Elements present in every run over elements present in any run. Elements: a table entity
        (its identity field set), a mapped child (owner identity, field set, target identity or "value"), an evidence
        concept.
"""
import argparse
import json
from pathlib import Path
import re
import sys

import yaml

REL_REF = re.compile(r"\b([A-Z][A-Za-z0-9]*)\.([a-z][a-z0-9_]*)\b")
CJK = re.compile(r"[一-鿿]")


def _expressions(node):
    out = [str(node["expression"]).replace('"', "").strip()] if node.get("expression") else []
    for ref in node.get("referent_mappings") or []:
        out += _expressions(ref)
    return out


def table_entities(doc):
    """{concept: {identity, children [(relationship, fields, target entity or None)], fields, datasets}}."""
    types = {c["concept"]: c.get("type") for c in doc["ontology"].get("ontology") or []}
    out = {}
    for cm in doc["model_mapping"].get("concept_mappings") or []:
        oms = cm.get("object_mappings") or []
        identity = frozenset(_expressions(oms[0])) if oms else frozenset()
        children = []
        for lm in cm.get("link_mappings") or []:
            for ch in lm.get("children") or []:
                target = ch["object_mapping"].get("concept")
                children.append((ch["relationship"], frozenset(_expressions(ch["object_mapping"])),
                                 target if types.get(target) == "EntityType" else None))
        out[cm["concept"]] = {"identity": identity, "children": children,
                              "fields": set(identity) | {f for _, fs, _ in children for f in fs},
                              "datasets": {f.split(".")[0] for f in identity}}
    return out


def match(produced, reference):
    scored = sorted((-len(p["fields"] & r["fields"]) / len(p["fields"] | r["fields"]), pn, rn)
                    for pn, p in produced.items() for rn, r in reference.items()
                    if p["datasets"] & r["datasets"] and p["fields"] | r["fields"])
    out, taken = {}, set()
    for score, pn, rn in scored:
        if score < 0 and pn not in out and rn not in taken:
            out[pn] = rn
            taken.add(rn)
    return out


def _ratio(num, den):
    return round(num / den, 3) if den else None


def _terms(ctx):
    for key in ("concept_synonyms", "relationship_synonyms"):
        for terms in (ctx.get(key) or {}).values():
            yield from terms
    for values in (ctx.get("value_synonyms") or {}).values():
        for terms in values.values():
            yield from terms


def _lang(term):
    return "zh" if CJK.search(term) else "en"


def score(produced, reference, reference_concepts):
    """One produced run against the reference. `reference_concepts`: {Concept.relationship: {catalog ids}}."""
    P, R = table_entities(produced), table_entities(reference)
    m = match(P, R)
    right_target = lambda t, rt: (t is None and rt is None) or (t is not None and m.get(t) == rt)
    ref_children = {}
    for rn, e in R.items():
        for _, fs, t in e["children"]:
            ref_children.setdefault(fs, []).append((rn, t))
    common = right = 0
    satisfied = set()
    for pn, e in P.items():
        for _, fs, t in e["children"]:
            refs = ref_children.get(fs)
            if not refs:
                continue
            common += 1
            hits = [(ro, rt) for ro, rt in refs if m.get(pn) == ro and right_target(t, rt)]
            right += bool(hits)
            satisfied |= {(ro, fs, rt) for ro, rt in hits}
    ref_total = sum(len(e["children"]) for e in R.values())

    rows = [r["relationship"] for r in reference["evidence_mapping"].get("evidence_mappings") or []]
    with_concept = [r for r in dict.fromkeys(rows) if reference_concepts.get(r)]
    got = {r.get("concept") for r in produced["evidence_mapping"].get("evidence_mappings") or []}

    ref_terms, prod_terms = {"en": set(), "zh": set()}, {"en": set(), "zh": set()}
    for t in _terms(reference["ontology"].get("ai_context") or {}):
        ref_terms[_lang(t)].add(t.lower())
    ctx = produced["ontology"].get("ai_context") or {}
    for t in _terms(ctx):
        prod_terms[_lang(t)].add(t.lower())
    elements = []
    for c in produced["ontology"].get("ontology") or []:
        if c.get("type") == "EntityType":
            elements.append((ctx.get("concept_synonyms") or {}).get(c["concept"], []))
            elements += [(ctx.get("relationship_synonyms") or {}).get(f"{c['concept']}.{r['name']}", [])
                         for r in c.get("relationships") or []]
    return {
        "entity_recall": _ratio(len(m), len(R)), "entity_precision": _ratio(len(m), len(P)),
        "identity_recall": _ratio(sum(P[p]["identity"] == R[r]["identity"] for p, r in m.items()), len(R)),
        "field_right_share": _ratio(right, common), "field_recall": _ratio(len(satisfied), ref_total),
        "fields_compared": common,
        "document_recall": _ratio(sum(bool(reference_concepts[r] & got) for r in with_concept), len(with_concept)),
        "synonym_term_recall": {k: _ratio(len(ref_terms[k] & prod_terms[k]), len(ref_terms[k])) for k in ("en", "zh")},
        "synonym_element_coverage": {k: _ratio(sum(any(_lang(t) == k for t in terms) for terms in elements),
                                               len(elements)) for k in ("en", "zh")},
        "matched": {p: r for p, r in sorted(m.items())},
        "reference_unmatched": sorted(set(R) - set(m.values())),
    }


def elements(doc):
    T = table_entities(doc)
    out = set()
    for e in T.values():
        out.add(("entity", e["identity"]))
        out |= {("field", e["identity"], fs, T[t]["identity"] if t in T else "value") for _, fs, t in e["children"]}
    out |= {("document", r["concept"]) for r in doc["evidence_mapping"].get("evidence_mappings") or [] if r.get("concept")}
    return out


def stability(runs):
    sets = [elements(r) for r in runs]
    union = set().union(*sets)
    return _ratio(len(set.intersection(*sets)), len(union)) if sets and union else None


def coverage_concepts(text):
    """{Concept.relationship: {catalog concept ids}} from the coverage tables (column "Ontology element")."""
    out, col = {}, None
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            col = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        lower = [c.lower() for c in cells]
        if "ontology element" in lower:
            col = lower.index("ontology element")
            continue
        if col is None or set(cells[0]) <= set("-: ") or len(cells) <= col:
            continue
        concept = cells[0].strip("`")
        for owner, rel in REL_REF.findall(cells[col]):
            out.setdefault(f"{owner}.{rel}", set()).add(concept)
    return out


def load(folder, prefix):
    folder = Path(folder)
    read = lambda name: yaml.safe_load((folder / name).read_text(encoding="utf-8"))
    return {"ontology": read(f"{prefix}_ontology.yaml"), "model_mapping": read(f"{prefix}_model.mapping.yaml"),
            "evidence_mapping": read(f"{prefix}_evidence.mapping.yaml")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--reference", type=Path, required=True, help="folder of the hand-written reference")
    parser.add_argument("--dataset", required=True, help="file prefix, e.g. manufacturing")
    parser.add_argument("runs", type=Path, nargs="+", help="run folders (exported documents and result.json)")
    args = parser.parse_args(argv)
    reference = load(args.reference, args.dataset)
    concepts = coverage_concepts((args.reference / "coverage.md").read_text(encoding="utf-8"))
    report, accepted = {"runs": {}}, []
    for run in args.runs:
        result = json.loads((run / "result.json").read_text(encoding="utf-8"))
        row = {"status": result["status"], "official": {k: v[0] for k, v in (result.get("official") or {}).items()}}
        if result["status"] == "accepted":
            doc = load(run, args.dataset)
            accepted.append(doc)
            row.update(score(doc, reference, concepts))
        report["runs"][str(run)] = row
    report["stability"] = stability(accepted) if len(accepted) == len(args.runs) else None
    print(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
