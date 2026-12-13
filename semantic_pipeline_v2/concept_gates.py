"""Gates for document-only concepts of Output B (C8, plan docs/plans/2026-11-26-v2-ontology-foundation.md, sections 8
and 11). Switch V2_CONCEPT_GATES, off by default; with it off the catalog is built exactly as before.

Only additions are gated: terms the given foundation and the semantic model do not have. A concept anchored on a
definition (`anchored_ids`) enters with its first link. A residual concept is, in this order:
- a synonym of an anchored concept when it carries one of its names (gate 4 in code; the model merge and the vote of
  the catalog build already ran on the residual concepts);
- anchored on a relationship of the foundation when it carries one of that relationship's names (not an addition);
- passages only (removed) when it is not typed: no value with a unit, no party, no dated event (gate 3);
- else a candidate that waits, with its reasons, unless it recurs in `V2_CONCEPT_MIN_DOCUMENTS` documents (gate 1),
  attaches to an entity of the foundation or the model (gate 2) and was kept by the vote. A passing one is `proposed`:
  listed for a person's review. Only an approved (`corrected`) concept is a link target or an Ask concept.
A candidate expires when its evidence documents are all gone or it gained no document in `V2_CONCEPT_EXPIRE_BUILDS`
builds. `review_budget` lists at most `V2_CONCEPT_REVIEW_BUDGET` proposed concepts at a time. No model call here.

Growth measure (OF-26), over catalogs built on a corpus added in steps (each step a source prefix; `--record` asks the
live model for prompts no recording holds):

    V2_CANDIDATE_VARIANT=hybrid12 .venv-v2/bin/python -B -m semantic_pipeline_v2.concept_gates growth --dataset manufacturing --steps 4 --record

(`hybrid12` is the variant the Output A recordings were made with; without `--record` only `--steps 1` replays.)
"""
import argparse
import json
import os
from pathlib import Path
import re

from . import concept_induction as ci
from .link_measures import on

SWITCH = "V2_CONCEPT_GATES"
VOTE = "kept by fewer runs of the vote than needed"
DEFAULTS = {"V2_CONCEPT_MIN_DOCUMENTS": 3, "V2_CONCEPT_REVIEW_BUDGET": 20, "V2_CONCEPT_EXPIRE_BUILDS": 3}


def enabled():
    return on(SWITCH)


def setting(name, environ=os.environ):
    try:
        return max(1, int(environ.get(name) or DEFAULTS[name]))
    except ValueError:
        return DEFAULTS[name]


def _key(text):
    """A normalised name (`ci._norm`: text with no Latin letter or digit keeps its own characters)."""
    return ci._norm(text or "")


def _names(c):
    return {_key(n) for n in [c["label"], *(c.get("synonyms") or [])]} - {""}


def _chunks(c):
    e = c["evidence"]
    return list(e["chunks"] if isinstance(e, dict) else e)


def _split(name):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).replace("_", " ")


def foundation_terms(foundation):
    """{normalised name: "Entity.relationship"} of every relationship of the foundation, from its name and its
    `relationship_synonyms`."""
    if foundation is None:
        return {}
    said = (foundation.ontology.get("ai_context") or {}).get("relationship_synonyms") or {}
    out = {}
    for entity, e in sorted(foundation.entities.items()):
        for rn in sorted(e["rels"]):
            for term in [_split(rn), *(said.get(f"{entity}.{rn}") or [])]:
                out.setdefault(_key(str(term)), f"{entity}.{rn}")
    return out


def _entity_terms(foundation):
    said = (foundation.ontology.get("ai_context") or {}).get("concept_synonyms") or {}
    return {e: [_split(e).lower(), *map(str, said.get(e) or [])] for e in sorted(foundation.entities)}


def _states(term, text):
    if re.search(r"[^\x00-\x7f]", term):
        return term in text
    return re.search(rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])", text, 0 if term.isupper() else re.I) is not None


def attaches(c, cards, foundation, texts):
    """Gate 2. The entity the concept attaches to, or None: through a link to a model field the foundation maps (or,
    without a foundation, to any model definition), else an entity type of the foundation (a table entity or a
    document entity) that its label, definition or evidence passages name."""
    for k in c.get("links") or ():
        card = cards.get(k["definition_id"])
        if card is None or k.get("status") == "rejected":
            continue
        if foundation is None:
            return card.get("dataset") or card["id"]
        found = foundation.field_relationship.get(f"{card.get('dataset')}.{card.get('name')}")
        if found:
            return found.split(".", 1)[0]
    if foundation is None:
        return None
    said = " ".join([c["label"], c.get("definition") or "", *texts])
    return next((e for e, terms in _entity_terms(foundation).items() if any(_states(t, said) for t in terms)), None)


SWITCH_EXAMPLE_UNIT = "V2_GATE3_EXAMPLE_UNIT"
_NUM = r"\d+(?:[.,]\d+)?"
_UNIT = re.compile(   # a number and a known unit word, or a currency code before the number
    rf"(?<![\w.]){_NUM}\s*(?:(?:days?|months?|years?|weeks?|hours?|usd|eur|cny|rmb|kg|g|t|mm|cm|m|km|pcs)\b"
    r"|个月|小时|公斤|[日天月年周%％$¥元件个套])"
    rf"|\b(?:USD|EUR|CNY|RMB)\s*{_NUM}|[$¥]\s*{_NUM}", re.I)


def example_unit(c):
    """The text of the first own example that states a number with a unit, or None."""
    return next((m.group(0) for x in c.get("examples") or () if (m := _UNIT.search(str(x)))), None)


def typed(c):
    """Gate 3. 'value with a unit', 'party', 'dated event', or None for a narrative clause."""
    if c.get("unit"):
        return "value with a unit"
    if c.get("type") == "party":
        return "party"
    if c.get("type") == "event" and any(re.search(r"\d", str(x)) for x in c.get("examples") or ()):
        return "dated event"
    if on(SWITCH_EXAMPLE_UNIT) and example_unit(c):   # last: a party or a dated event keeps its result
        return "value with a unit"
    return None


def apply(dataset, result, chunks, cards, foundation, previous=None, environ=os.environ):
    """The gated catalog result: a new version (see the module docstring). `previous` are the records of the earlier
    version, for expiry. Adds `gates` {settings, listed, waiting, passages_only, expired, synonyms} to the result."""
    from .concept_catalog import VOTE_MIN, _reversion
    votes = result.get("votes") or {}
    need, stale_after = setting("V2_CONCEPT_MIN_DOCUMENTS", environ), setting("V2_CONCEPT_EXPIRE_BUILDS", environ)
    source = {c["chunk_id"]: c["source"] for c in chunks}
    text = {c["chunk_id"]: c["text"] for c in chunks}
    order = {c["chunk_id"]: n for n, c in enumerate(chunks)}
    anchored = set(result["anchored_ids"])
    concepts = [dict(c) for c in result["concepts"]]
    by_id = {c["id"]: c for c in concepts}
    names = {}   # a name of an anchored concept or of a definition it links -> that concept
    for c in concepts:
        if c["id"] in anchored:
            card_names = {_key(n) for k in c["links"] if k["definition_id"] in cards
                          for n in (cards[k["definition_id"]]["label"], _split(cards[k["definition_id"]]["name"]))}
            for n in sorted(_names(c) | card_names):
                names.setdefault(n, c["id"])
    terms = foundation_terms(foundation)
    earlier = {r["id"]: r for r in previous or ()}
    report = {"settings": {k: setting(k, environ) for k in DEFAULTS}, "listed": [], "waiting": [], "passages_only": [],
              "expired": [], "synonyms": []}
    kept = []
    for c in concepts:
        evidence = [e for e in _chunks(c) if e in source]
        documents = len({source[e] for e in evidence})
        if c["id"] in anchored:
            c["status"] = "proposed" if c["status"] == "candidate" else c["status"]   # OF-29: never gated
            kept.append(c)
            continue
        same = next((names[n] for n in sorted(_names(c)) if n in names), None)
        if same:   # gate 4: the same meaning as an anchored concept is a synonym on it
            head = by_id[same]
            known = _names(head)
            head["synonyms"] = head["synonyms"] + [x for x in [c["label"], *c["synonyms"]]
                                                   if not (_key(x) in known or known.add(_key(x)))]
            head["evidence"] = {**head["evidence"], "chunks": sorted(set(_chunks(head)) | set(evidence), key=order.get)}
            report["synonyms"].append({"label": c["label"], "into": same})
            continue
        anchor = next((terms[n] for n in sorted(_names(c)) if n in terms), None)
        if anchor:   # the foundation has the term: not an addition
            kept.append({**c, "gate": {"anchor": anchor}})
            continue
        kind = typed(c)
        if kind is None:
            report["passages_only"].append({"id": c["id"], "label": c["label"], "documents": documents,
                                            "passages": len(evidence), "unit": c.get("unit"), "type": c.get("type"),
                                            "examples": list(c.get("examples") or ())})   # report only: what the admin preview shows
            continue
        entity = attaches(c, cards, foundation, [text[e] for e in evidence])
        old = (earlier.get(c["id"]) or {}).get("gate") or {}
        voted = votes[c["id"]] >= VOTE_MIN if c["id"] in votes else (
            VOTE not in (old.get("waits") or "") if old else c["status"] != "candidate")   # an earlier concept
        reasons = ([] if voted else [VOTE]) + (
            [] if documents >= need else [f"recurs in {documents} of {need} documents"]) + (
            [] if entity else ["attaches to nothing"])
        stale = old["builds_without_new_document"] + 1 if "documents" in old and documents <= old["documents"] else 0
        if reasons and stale >= stale_after:
            report["expired"].append({"id": c["id"], "label": c["label"], "documents": documents,
                                      "reason": f"no new document in {stale_after} builds"})
            continue
        c.update(status="candidate" if reasons else "proposed", gate={
            "documents": documents, "attaches": entity, "typed": kind, "passed": not reasons,
            **({"typed_by": example_unit(c)} if kind == "value with a unit" and not c.get("unit") else {}),
            "waits": "; ".join(reasons) or None, "builds_without_new_document": stale})
        report["waiting" if reasons else "listed"].append({"id": c["id"], "label": c["label"], "documents": documents,
                                                          "evidence": len(evidence), "waits": c["gate"]["waits"]})
        kept.append(c)
    ids = {c["id"] for c in kept}
    for r in previous or ():   # a candidate whose evidence documents were all removed
        if r["id"] not in ids and (r.get("gate") or {}).get("waits") and not any(e in source for e in _chunks(r)):
            report["expired"].append({"id": r["id"], "label": r["label"], "documents": 0,
                                      "reason": "evidence documents removed"})
    out = _reversion(dataset, {**result, "concepts": kept}, [], 0)
    out["gates"] = report
    return out


def review_budget(concepts, environ=os.environ):
    """OF-24. Of the concepts that passed the gates and wait for a person (`proposed`), the top
    `V2_CONCEPT_REVIEW_BUDGET` by evidence chunks stay listed; the rest wait as candidates ('review budget').
    Approved or rejected concepts leave the queue, so the next ones are listed."""
    queue = sorted((c for c in concepts if (c.get("gate") or {}).get("passed") and c["status"] == "proposed"),
                   key=lambda c: (-len(_chunks(c)), -c["gate"]["documents"], c["id"]))
    late = {c["id"] for c in queue[setting("V2_CONCEPT_REVIEW_BUDGET", environ):]}
    return [{**c, "status": "candidate", "gate": {**c["gate"], "waits": "review budget"}} if c["id"] in late else c
            for c in concepts]


def waits(concept):
    """Why a gated candidate cannot be approved yet, or None."""
    return (concept.get("gate") or {}).get("waits") if concept.get("status") == "candidate" else None


def entity_type(concept, foundation):
    """The entity type of the foundation a concept attaches to, or None: the one its gate found, the one of a foundation
    relationship it is anchored on, else the one that reads a model field its link names (through the mapping)."""
    if foundation is None:
        return None
    gate = concept.get("gate") or {}
    if gate.get("attaches"):
        return gate["attaches"]
    if gate.get("anchor"):
        return gate["anchor"].split(".", 1)[0]
    from .ontology import definition_ref
    for k in concept.get("links") or ():
        found = None if k.get("status") == "rejected" else foundation.field_relationship.get(definition_ref(k["definition_id"]))
        if found:
            return found.split(".", 1)[0]
    return None


def owner_report(dataset, catalog):
    """OF-25. Markdown for the foundation's owner: the terms it lacks, with their document counts and tier."""
    g = catalog["gates"]
    rows = [(x, "listed for review") for x in g["listed"]] + [(x, "candidate") for x in g["waiting"]] + [
        (x, "passages only") for x in g["passages_only"]] + [(x, "expired") for x in g["expired"]]
    lines = [f"# Terms the foundation lacks: {dataset}", "",
             f"Catalog version {catalog['version']}. The build never writes into the foundation files.",
             f"A term needs {g['settings']['V2_CONCEPT_MIN_DOCUMENTS']} documents. Only a person adds a term to the "
             "foundation.", "", "| Term | Documents | Tier | Waits because |", "|---|---|---|---|"]
    lines += [f"| {x['label']} | {x['documents']} | {tier} | {x.get('waits') or x.get('reason') or ''} |"
              for x, tier in sorted(rows, key=lambda r: (-r[0]["documents"], r[0]["label"]))]
    return "\n".join(lines) + "\n"


def write_owner_report(out_dir, dataset, catalog):
    path = Path(out_dir) / f"{dataset}-owner-report.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(owner_report(dataset, catalog), encoding="utf-8")
    return path


def growth(steps, definitions):
    """OF-26. `steps` [(documents in the corpus, catalog result)] of a corpus added in steps. Per step: concepts the
    catalog shows (no candidate) per 100 documents, anchored and document-only, and whether the anchored ones stay
    within `definitions` (the model's definitions plus the foundation's relationships)."""
    rows = []
    for documents, catalog in steps:
        shown = [c for c in catalog["concepts"] if c["status"] != "candidate"]
        anchored = sum(c["id"] in catalog["anchored_ids"] or "anchor" in (c.get("gate") or {}) for c in shown)
        per = lambda n: round(100 * n / documents, 1) if documents else None   # noqa: E731
        rows.append({"documents": documents, "anchored": anchored, "document_only": len(shown) - anchored,
                     "candidates": len(catalog["concepts"]) - len(shown),
                     "per_100": {"anchored": per(anchored), "document_only": per(len(shown) - anchored),
                                 "all": per(len(shown))},
                     "anchored_within_definitions": anchored <= definitions})
    return rows


def _growth_command(args):
    """Output A once for the whole dataset (recorded or live), then a catalog per source prefix."""
    from . import concept_catalog as cc
    from .chunk_index import MistralEmbedder
    from .interpreter import RECORDED_DECISION_MODEL, RECORDED_MODEL
    from .embedding_cache import CachedEmbedder
    from .foundation import load
    key = os.environ.get("MISTRAL_API_KEY", "").strip()
    live = (ci.InductionChat(key, cc.DEFAULT_MODEL), cc.DecisionChat(key, cc.DECISION_MODEL), MistralEmbedder(key)) \
        if args.record else (None, None, None)
    full = cc.run_anchored(args.dataset, offline=not args.record, live_chat=live[0], live_decision_chat=live[1],
                           live_embedder=live[2])
    names = (cc.DEFAULT_MODEL, cc.DECISION_MODEL) if args.record else (RECORDED_MODEL, RECORDED_DECISION_MODEL)
    chat = cc.RoutedChat(ci.CachedChat(full["_cache"], live[0], names[0]), cc.CatalogChat(full["_cache"], live[1], names[1]))
    embedder, workspace = CachedEmbedder(full["_embeddings"], live[2]), full["_workspace"]
    chunks, records, templated = full["_chunks"], full["_records"], set(full["output_a"]["templated_sources"])
    sources = list(dict.fromkeys(c["source"] for c in chunks))
    steps = []
    try:
        for n in range(1, args.steps + 1):
            keep = set(sources[:round(len(sources) * n / args.steps)])
            part = [c for c in chunks if c["source"] in keep]
            ids = {c["chunk_id"] for c in part}
            catalog = full["catalog"] if n == args.steps else cc.build_anchored_catalog(
                workspace["id"], part, [r for r in records if r["chunk_id"] in ids], workspace, chat, embedder,
                templated=templated & keep)
            steps.append((len(keep), catalog))
    finally:
        if args.record:
            full["_cache"].save(model=f"{cc.DEFAULT_MODEL} (induction), {cc.DECISION_MODEL} (catalog steps)")
            full["_embeddings"].save()
    foundation = load(args.dataset)
    extra = sum(len(e["rels"]) for name, e in foundation.entities.items() if name not in foundation.bound) \
        if foundation else 0
    definitions = len(cc.load_cards(workspace)) + extra
    print(json.dumps({"dataset": args.dataset, "definitions": definitions, "gates": enabled(),
                      "steps": growth(steps, definitions)}, indent=1))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Growth of Output B per 100 documents (OF-26)")
    sub = parser.add_subparsers(dest="command", required=True)
    g = sub.add_parser("growth")
    g.add_argument("--dataset", choices=("manufacturing", "finance", "vehicle-npi"), required=True)
    g.add_argument("--steps", type=int, default=4)
    g.add_argument("--record", action="store_true", help="ask the live model for prompts no recording holds")
    _growth_command(parser.parse_args(argv))


if __name__ == "__main__":
    main()
