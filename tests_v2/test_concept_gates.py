"""C8: gates for document-only concepts in Output B (plan docs/plans/2026-11-26-v2-ontology-foundation.md, sections 8,
9 and 11), cases OF-18 to OF-26 and OF-29.

Only additions are gated: a term the foundation does not have. A concept anchored on a definition enters with its first
link. Documents, terms and model replies are synthetic test doubles with made-up names; the foundation is the small
synthetic one of test_ontology_foundation, written to a temporary folder.
"""
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from test_catalog_anchored import Script, WordEmbedder, rec
from test_ontology_foundation import ON, write_foundation
from test_link_groups import M
from semantic_pipeline_v2 import concept_catalog as cc
from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2.catalog_api import apply_concepts
from semantic_pipeline_v2.evidence_links import concept_cards
from semantic_pipeline_v2.workspace import load_workspace

ROOT = Path(__file__).resolve().parents[1]
H = M + "Sales_SalesOrderHeader/"
TOTAL, SUBTOTAL = H + "TotalDue", H + "SubTotal"
NOW = "2026-11-27T00:00:00Z"
GATES = ("V2_CONCEPT_GATES", "V2_CONCEPT_MIN_DOCUMENTS", "V2_CONCEPT_REVIEW_BUDGET", "V2_CONCEPT_EXPIRE_BUILDS")

# made-up terms: keyword in a passage -> the concept the induction double proposes for it
PENALTY = {"label": "Lateness surcharge", "type": "measure", "unit": "percent", "examples": ["2 percent per week"],
           "definition": "Surcharge per week the agreement charges when goods arrive late."}
GRACE = {"label": "Grace interval", "type": "measure", "unit": "days", "examples": ["5 days"],
         "definition": "Days of grace before a reminder is sent."}
NARRATIVE = {"label": "Friendly cooperation spirit", "type": "obligation", "unit": None, "examples": [],
             "definition": "The parties intend to work together in a friendly way."}


@pytest.fixture(scope="module")
def ws():
    return load_workspace("manufacturing")


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Gates on, the synthetic foundation read from its temporary folder at run time."""
    for name in GATES + ("V2_ONTOLOGY",):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    folder = tmp_path / "foundation"
    write_foundation(folder)
    real = fd.load
    monkeypatch.setattr(fd, "load", lambda dataset, *_, **__: real(dataset, folder, environ=ON))
    return folder


def induce(terms):
    """Induction double: each term whose keyword a chunk states is proposed with exactly those chunks as evidence."""
    def reply(data):
        out = []
        for keyword, term in terms.items():
            ids = [c["id"] for c in data["chunks"] if keyword in c["text"]]
            if ids:
                out.append({"synonyms": [], "grain": None, **term, "evidence": ids})
        return {"concepts": out}
    return reply


def corpus(*docs):
    """docs: (source, text) pairs, one chunk each."""
    chunks = [{"chunk_id": f"c{n}", "text": text, "title": source, "source": source}
              for n, (source, text) in enumerate(docs, 1)]
    return chunks, [rec(c["chunk_id"], None, "none", source=c["source"]) for c in chunks]


def build(ws, chunks, records, terms, *, same=None, embedder=None, previous=None):
    chat = Script(induce=induce(terms), same=same or {"same": []}, match={"decisions": []})
    catalog = cc.build_anchored_catalog("manufacturing", chunks, records, ws, chat, embedder or WordEmbedder(),
                                        now=NOW, previous=previous)
    return catalog, chat


def named(catalog, label):
    return [c for c in catalog["concepts"] if c["label"] == label or label in c["synonyms"]]


def penalty_docs(n):
    return [(f"src:doc{k}", f"The agreement sets a surcharge of 2 percent per week, document {k}.") for k in range(1, n + 1)]


# ---------------------------------------------------------------- OF-18, OF-19: recurrence, tiers, expiry

def test_of18_a_typed_term_in_two_documents_is_a_candidate_with_count_two_and_never_offered(ws, env):
    chunks, records = corpus(*penalty_docs(2))
    [term] = named(build(ws, chunks, records, {"surcharge": PENALTY})[0], "Lateness surcharge")
    assert term["status"] == "candidate" and term["gate"]["documents"] == 2 and not term["gate"]["passed"]
    assert "recurs in 2 of 3 documents" in term["gate"]["waits"]
    assert concept_cards([term]) == {}                                     # not a link target, not an Ask concept


def test_of18_without_the_switch_the_same_term_is_proposed_as_today(ws, env, monkeypatch):
    monkeypatch.delenv("V2_CONCEPT_GATES")
    chunks, records = corpus(*penalty_docs(2))
    catalog, _ = build(ws, chunks, records, {"surcharge": PENALTY})
    [term] = named(catalog, "Lateness surcharge")
    assert term["status"] == "proposed" and "gate" not in term and "gates" not in catalog


def test_of18_the_gates_add_no_model_call(ws, env, monkeypatch):
    """Cost rule: the same corpus and replies, switch off and on, ask the model the same number of times."""
    chunks, records = corpus(*penalty_docs(3), ("src:x", "The parties intend friendly cooperation."))
    terms = {"surcharge": PENALTY, "friendly": NARRATIVE}
    _, on = build(ws, chunks, records, terms)
    monkeypatch.delenv("V2_CONCEPT_GATES")
    _, off = build(ws, chunks, records, terms)
    assert len(on.calls) == len(off.calls) > 0


def test_of19_a_third_document_lists_the_term_for_review_and_approval_makes_it_a_document_concept(ws, env):
    chunks, records = corpus(*penalty_docs(3))
    [term] = named(build(ws, chunks, records, {"surcharge": PENALTY})[0], "Lateness surcharge")
    assert term["status"] == "proposed" and term["gate"]["passed"] and term["gate"]["documents"] == 3
    assert term["gate"]["attaches"] == "Agreement" and term["gate"]["typed"] == "value with a unit"
    assert concept_cards([term]) == {}                                     # listed, not yet approved
    approved = apply_concepts([term], {("concept", term["id"]): [
        {"patch": {"status": "corrected"}, "actor": "admin", "revision": 1, "at": NOW}]})
    assert list(concept_cards(approved)) == [term["id"]]


def test_of19_the_third_document_added_by_an_incremental_update_passes_the_gate(ws, env):
    chunks, records = corpus(*penalty_docs(3))
    chat = Script(induce=induce({"surcharge": PENALTY}), same={"same": []}, match={"decisions": []})
    first = cc.build_from_links("manufacturing", chunks[:2], records[:2], chat, WordEmbedder(), now=NOW)
    assert [c["status"] for c in named(first, "Lateness surcharge")] == ["candidate"]
    nxt = cc.build_from_links("manufacturing", chunks, records, chat, WordEmbedder(), now=NOW,
                              previous=first["concepts"])
    assert nxt["stats"].get("incremental")
    [term] = named(nxt, "Lateness surcharge")
    assert term["status"] == "proposed" and term["gate"]["documents"] == 3


def test_a_candidate_that_gains_no_document_expires_after_the_set_number_of_builds(ws, env, monkeypatch):
    monkeypatch.setenv("V2_CONCEPT_EXPIRE_BUILDS", "2")
    chunks, records = corpus(*penalty_docs(2))
    chat = Script(induce=induce({"surcharge": PENALTY}), same={"same": []}, match={"decisions": []})
    previous, seen = None, []
    for _ in range(3):
        catalog = cc.build_from_links("manufacturing", chunks, records, chat, WordEmbedder(), now=NOW, previous=previous)
        seen.append([c["gate"]["builds_without_new_document"] for c in named(catalog, "Lateness surcharge")])
        previous = catalog["concepts"]
    assert seen == [[0], [1], []]
    assert [(e["label"], e["reason"]) for e in catalog["gates"]["expired"]] == [
        ("Lateness surcharge", "no new document in 2 builds")]


def test_a_candidate_whose_documents_are_all_removed_expires(ws, env):
    chunks, records = corpus(*penalty_docs(2))
    first, _ = build(ws, chunks, records, {"surcharge": PENALTY})
    others, other_records = corpus(("src:other", "Nothing of note here."))
    others[0]["chunk_id"] = other_records[0]["chunk_id"] = "c9"
    nxt, _ = build(ws, others, other_records, {"surcharge": PENALTY}, previous=first["concepts"])
    assert named(nxt, "Lateness surcharge") == []
    assert [(e["label"], e["reason"]) for e in nxt["gates"]["expired"]] == [
        ("Lateness surcharge", "evidence documents removed")]


# ---------------------------------------------------------------- OF-20, OF-29: anchored concepts are not gated

def value_docs(ident, n, text="The order states a total due of 500 USD."):
    chunks = [{"chunk_id": f"c{k}", "text": f"{text} Document {k}.", "title": f"d{k}", "source": f"src:d{k}"}
              for k in range(1, n + 1)]
    records = [rec(c["chunk_id"], None, source=c["source"]) | {"definition_id": ident, "canonical_definition_id": ident,
                                                               "stated_value": "500"} for c in chunks]
    return chunks, records


def test_of20_a_definition_stated_in_ten_documents_is_one_anchored_concept_and_no_second_definition(ws, env, monkeypatch):
    from semantic_pipeline_v2.definition_cards import load_cards
    label = load_cards(ws)[TOTAL]["label"]                               # the induction double restates the field
    chunks, records = value_docs(TOTAL, 10)
    term = {"label": label, "type": "measure", "unit": "USD", "examples": ["500 USD"],
            "definition": "The total an order states as due."}
    catalog, _ = build(ws, chunks, records, {"total due": term})
    [one] = named(catalog, label)
    assert one["id"] in catalog["anchored_ids"] and "gate" not in one
    assert not [c for c in catalog["concepts"] if c["id"] not in catalog["anchored_ids"]]
    assert catalog["gates"]["synonyms"] == [{"label": label, "into": one["id"]}]
    monkeypatch.delenv("V2_CONCEPT_GATES")                                # today: a second, document concept
    today, _ = build(ws, chunks, records, {"total due": term})
    assert [c["id"] for c in named(today, label) if c["id"] not in today["anchored_ids"]] == ["doc:sales-order-total-due"]


def test_of29_a_definition_stated_in_one_document_is_anchored_without_a_candidate(ws, env, monkeypatch):
    monkeypatch.setenv("V2_CONCEPT_MIN_DOCUMENTS", "50")                  # never consulted for an anchored concept
    chunks, records = value_docs(SUBTOTAL, 1, "The order states a subtotal of 400 USD.")
    catalog, _ = build(ws, chunks, records, {})
    [one] = catalog["concepts"]
    assert one["id"] in catalog["anchored_ids"] and one["status"] == "proposed" and "gate" not in one
    assert catalog["gates"]["waiting"] == [] and catalog["gates"]["listed"] == []
    monkeypatch.delenv("V2_CONCEPT_GATES")                                # today: one passage leaves it a candidate
    assert build(ws, chunks, records, {})[0]["concepts"][0]["status"] == "candidate"


def test_a_term_the_foundation_names_is_anchored_on_its_relationship_not_gated(ws, env):
    """`warranty_period` is a relationship of the document entity Agreement: not an addition, even in one document."""
    chunks, records = corpus(("src:w", "The warranty period is 24 months."))
    term = {"label": "Warranty period", "type": "measure", "unit": "months", "examples": ["24 months"],
            "definition": "Months the goods are covered."}
    [one] = named(build(ws, chunks, records, {"warranty": term})[0], "Warranty period")
    assert one["gate"] == {"anchor": "Agreement.warranty_period"}


# ---------------------------------------------------------------- OF-21 to OF-23: typed, distinct, attached

def test_of21_a_narrative_clause_in_five_documents_is_no_concept_and_its_passages_keep_their_links(ws, env, monkeypatch):
    chunks = [{"chunk_id": f"c{k}", "text": f"The parties intend friendly cooperation, sales order SO{k}.",
               "title": f"d{k}", "source": f"src:d{k}"} for k in range(1, 6)]
    number = H + "SalesOrderNumber"
    records = [rec(c["chunk_id"], None, "is_about", source=c["source"]) | {"definition_id": number,
                                                                          "canonical_definition_id": number}
               for c in chunks]
    before = json.dumps(records, sort_keys=True)
    catalog, _ = build(ws, chunks, records, {"friendly": NARRATIVE})
    assert named(catalog, NARRATIVE["label"]) == []
    assert [(p["label"], p["documents"]) for p in catalog["gates"]["passages_only"]] == [(NARRATIVE["label"], 5)]
    assert json.dumps(records, sort_keys=True) == before and all(r["relation"] == "is_about" for r in records)
    monkeypatch.delenv("V2_CONCEPT_GATES")
    assert len(named(build(ws, chunks, records, {"friendly": NARRATIVE})[0], NARRATIVE["label"])) == 1


class SynonymEmbedder(WordEmbedder):
    """Double: the two wordings of the surcharge share one vector; anything else is a bag of words."""

    def embed(self, texts):
        same = np.eye(64)[0].tolist()
        return [same if ("surcharge" in t.lower() or "滞纳金" in t) else v for t, v in zip(texts, super().embed(texts))]


def test_of22_two_wordings_in_two_languages_are_one_concept_whose_documents_add_up(ws, env):
    chunks, records = corpus(*penalty_docs(2), ("src:zh", "协议约定每周 2 percent 的滞纳金。"))
    zh = {**PENALTY, "label": "滞纳金", "definition": "协议约定的逾期滞纳金比例。"}
    confirm = lambda data: {"same": data["pairs"]}                           # noqa: E731
    catalog, chat = build(ws, chunks, records, {"surcharge": PENALTY, "滞纳金": zh}, same=confirm,
                          embedder=SynonymEmbedder())
    [one] = named(catalog, "Lateness surcharge")
    assert {one["label"], *one["synonyms"]} == {"Lateness surcharge", "滞纳金"}
    assert one["gate"]["documents"] == 3 and one["status"] == "proposed"
    assert any(task == "same" for task, _, _ in chat.calls)               # gate 4 uses the existing merge


def test_of23_a_typed_recurring_term_that_attaches_to_nothing_stays_a_candidate(ws, env, monkeypatch):
    chunks, records = corpus(*[(f"src:g{k}", f"A grace interval of 5 days applies, note {k}.") for k in range(1, 4)])
    [term] = named(build(ws, chunks, records, {"grace": GRACE})[0], "Grace interval")
    assert term["status"] == "candidate" and term["gate"]["documents"] == 3
    assert term["gate"]["attaches"] is None and term["gate"]["waits"] == "attaches to nothing"
    monkeypatch.delenv("V2_CONCEPT_GATES")
    assert named(build(ws, chunks, records, {"grace": GRACE})[0], "Grace interval")[0]["status"] == "proposed"


# ---------------------------------------------------------------- OF-24: review budget

def passed(n):
    return [{"id": f"doc:t{k}", "label": f"Term {k}", "status": "proposed", "origin": "document",
             "evidence": {"catalog_version": "v", "chunks": [f"c{j}" for j in range(k % 7 + 1)]},
             "gate": {"documents": 3, "attaches": "Agreement", "typed": "party", "passed": True, "waits": None,
                      "builds_without_new_document": 0}} for k in range(n)]


def test_of24_forty_passing_candidates_show_twenty_most_evidenced_and_the_rest_wait(monkeypatch):
    from semantic_pipeline_v2 import concept_gates as cg
    monkeypatch.delenv("V2_CONCEPT_REVIEW_BUDGET", raising=False)
    out = cg.review_budget(passed(40))
    listed = [c for c in out if c["status"] == "proposed"]
    assert len(listed) == 20 and all(c["gate"]["waits"] == "review budget" for c in out if c not in listed)
    assert min(len(c["evidence"]["chunks"]) for c in listed) >= max(
        len(c["evidence"]["chunks"]) for c in out if c not in listed)
    monkeypatch.setenv("V2_CONCEPT_REVIEW_BUDGET", "5")
    assert sum(c["status"] == "proposed" for c in cg.review_budget(passed(40))) == 5
    approved = [{**c, "status": "corrected"} if n < 20 else c for n, c in enumerate(passed(40))]
    assert sum(c["status"] == "proposed" for c in cg.review_budget(approved)) == 5   # approved ones leave the queue


def test_of24_the_review_api_lists_twenty_and_a_waiting_candidate_cannot_be_approved(tmp_path, monkeypatch):
    from test_catalog_graph import DATASET, pg_bin, seed
    from test_workspace import running_server
    from semantic_pipeline_v2.semantic_store import SemanticStore
    from semantic_pipeline_v2.workspace import review_database
    from urllib.parse import urlencode
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    monkeypatch.delenv("V2_CONCEPT_REVIEW_BUDGET", raising=False)
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed(database)
        concepts = [{**c, "definition": "d", "synonyms": [], "examples": [], "type": "party", "unit": None,
                     "grain": None, "links": [], "evidence": {"catalog_version": "cat-2", "chunks": ["c-open"]},
                     "actor": "pipeline-b"} for c in passed(40)]
        SemanticStore(database).write_catalog(DATASET, "cat-2", concepts)
        read = call("GET", "/api/catalog?" + urlencode({"dataset": DATASET}))[1]["concepts"]
        status = {c["id"]: c["status"] for c in read}
        assert sum(s == "proposed" for s in status.values()) == 20 and sum(s == "candidate" for s in status.values()) == 20
        waiting = sorted(k for k, s in status.items() if s == "candidate")
        code, out = call("POST", "/api/catalog-correction/approve-all",
                         {"dataset": DATASET, "kind": "concept", "items": waiting[:2]})
        assert code == 200 and out["approved"] == 0 and out["skipped"]["waiting"] == 2
        code, out = call("POST", "/api/catalog-correction", {"dataset": DATASET, "kind": "concept",
                                                             "conceptId": waiting[0], "patch": {"status": "corrected"}})
        assert code == 400 and "waits" in out["error"]
        listed = sorted(k for k, s in status.items() if s == "proposed")
        assert call("POST", "/api/catalog-correction/approve-all",
                    {"dataset": DATASET, "kind": "concept", "items": listed})[1]["approved"] == 20
        read = call("GET", "/api/catalog?" + urlencode({"dataset": DATASET}))[1]["concepts"]
        assert sum(c["status"] == "proposed" for c in read) == 20                   # the next twenty are listed


# ---------------------------------------------------------------- OF-25: the foundation is never written; owner report

def digest(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(folder).glob("*")) if p.is_file()}


def test_of25_the_foundation_files_are_byte_identical_and_the_owner_report_lists_the_terms(ws, env, tmp_path):
    from semantic_pipeline_v2 import concept_gates as cg
    packs = {d: digest(ROOT / d) for d in ("demo_data/manufacturing/ontology", "demo_data/finance/ontology")}
    before = digest(env)
    chunks, records = corpus(*penalty_docs(3), *[(f"src:g{k}", f"A grace interval of 5 days, note {k}.") for k in (1, 2)])
    catalog, _ = build(ws, chunks, records, {"surcharge": PENALTY, "grace": GRACE})
    path = cg.write_owner_report(tmp_path / "out", "manufacturing", catalog)
    assert digest(env) == before and {d: digest(ROOT / d) for d in packs} == packs
    assert path == tmp_path / "out" / "manufacturing-owner-report.md"
    text = path.read_text()
    assert "| Lateness surcharge | 3 |" in text and "listed for review" in text
    assert "| Grace interval | 2 |" in text and "recurs in 2 of 3 documents" in text


# ---------------------------------------------------------------- OF-26: growth measure

def test_of26_growth_reports_concepts_per_hundred_documents_and_checks_anchored_against_definitions(ws, env):
    from semantic_pipeline_v2 import concept_gates as cg
    steps = []
    for n in (3, 6, 9, 12):
        chunks, records = value_docs(TOTAL, n)
        extra, extra_records = corpus(*penalty_docs(n))
        for k, (c, r) in enumerate(zip(extra, extra_records), n + 1):
            c["chunk_id"] = r["chunk_id"] = f"c{k}"
        catalog, _ = build(ws, chunks + extra, records + extra_records, {"surcharge": PENALTY})
        steps.append((2 * n, catalog))
    rows = cg.growth(steps, definitions=2)
    assert [(r["documents"], r["anchored"], r["document_only"]) for r in rows] == [
        (6, 1, 1), (12, 1, 1), (18, 1, 1), (24, 1, 1)]
    assert rows[0]["per_100"] == {"anchored": 16.7, "document_only": 16.7, "all": 33.3}
    assert rows[-1]["per_100"]["all"] == 8.3 and all(r["anchored_within_definitions"] for r in rows)
    assert not cg.growth(steps[:1], definitions=0)[0]["anchored_within_definitions"]


# ---------------------------------------------------------------- G3: an own example states a value with a unit

from semantic_pipeline_v2 import concept_gates as cg


def _c(*examples, **kw):
    return {"label": "x", "unit": None, "type": "obligation", "examples": list(examples), **kw}


def test_g3_1_switch_off_an_example_with_a_unit_does_not_type_the_concept(monkeypatch):
    monkeypatch.delenv("V2_GATE3_EXAMPLE_UNIT", raising=False)
    assert cg.typed(_c("质保期为 12 个月")) is None


@pytest.mark.parametrize("example", ["质保期为 12 个月", "price valid for 60 days", "0.5% per day", "USD 47.35 per kg",
                                     "价格有效期为 60日", "总价 3000 元"])
def test_g3_2_switch_on_a_number_with_a_unit_types_the_concept(monkeypatch, example):
    monkeypatch.setenv("V2_GATE3_EXAMPLE_UNIT", "1")
    assert cg.typed(_c(example)) == "value with a unit"


@pytest.mark.parametrize("example", ["Clause 5 applies", "第 3 条", "2025", "Party A", "Version 2 targets", "part code A7m"])
def test_g3_3_switch_on_examples_without_a_unit_do_not_type_the_concept(monkeypatch, example):
    monkeypatch.setenv("V2_GATE3_EXAMPLE_UNIT", "1")
    assert cg.typed(_c(example)) is None


def test_g3_4_switch_on_unit_party_and_event_results_are_unchanged(monkeypatch):
    monkeypatch.setenv("V2_GATE3_EXAMPLE_UNIT", "1")
    assert cg.typed(_c("12 days", unit="days")) == "value with a unit"
    assert cg.typed(_c("12 days", type="party")) == "party"
    assert cg.typed(_c("signed on 2026-01-02", type="event")) == "dated event"


def test_g3_5_switch_on_the_npi_shape_reaches_the_documents_and_vote_gates(ws, env, monkeypatch):
    warranty = {"label": "Remedy window", "type": "obligation", "unit": None, "examples": ["质保期为 12 个月"],
                "definition": "How long the seller warrants the goods."}
    chunks, records = corpus(*[(f"src:w{k}", f"合同 {k}：质保期为 12 个月。") for k in range(1, 4)])
    catalog, _ = build(ws, chunks, records, {"质保期": warranty})
    assert named(catalog, "Remedy window") == []                           # today: removed at gate 3
    monkeypatch.setenv("V2_GATE3_EXAMPLE_UNIT", "1")
    catalog, _ = build(ws, chunks, records, {"质保期": warranty})
    [term] = named(catalog, "Remedy window")
    assert term["gate"]["typed"] == "value with a unit" and term["gate"]["typed_by"] == "12 个月"
    assert term["gate"]["documents"] == 3 and catalog["gates"]["passages_only"] == []
