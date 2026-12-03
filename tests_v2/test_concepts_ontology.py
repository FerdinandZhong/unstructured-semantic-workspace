"""Concepts step, 28 November 2026 (docs/plans/2026-11-28-v2-concepts-gates-ontology.md): the ontology stage with the
given foundation (CG-B1 to CG-B5), the read and download routes (CG-B6, CG-B9), Ask behind its own switch (CG-B12,
CG-B13), the gate and the entity type in the catalog read (CG-A6, CG-A7 server side), and the gate override on approval
(CG-A1, CG-A3 to CG-A5 server side). Model replies are scripted test doubles; the foundation is a synthetic one."""
import copy
import json
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
import yaml

from test_approve_all import seed_gated
from test_catalog_graph import DATASET, HIDDEN, OPEN, link, pg_bin, seed, session
from test_ontology_foundation import ROOT, write_foundation
from test_ontology_stage import FakeChat, synonyms_for
from test_workspace import running_server
from semantic_pipeline_v2 import foundation as fd, ontology as on
from semantic_pipeline_v2.semantic_store import SemanticStore
from semantic_pipeline_v2.workspace import review_database

MODEL = yaml.safe_load((ROOT / fd.MODELS["manufacturing"]).read_text())
GIVEN_CONTEXT = {"instructions": "Totals come from tables. Keep this text.",
                 "concept_synonyms": {"SalesOrder": ["sales order", "销售订单"], "Customer": ["client"]},
                 "relationship_synonyms": {"SalesOrder.subtotal": ["net amount"]},
                 "value_synonyms": {"Amount": {"100": ["one hundred"]}}}


def term(ident, status, label=None, chunks=("c7",), unit="months"):
    return {"id": ident, "label": label or ident, "type": "measure", "unit": unit, "origin": "document", "status": status,
            "definition": f"{ident} as the documents state it.", "synonyms": [], "examples": [f"{ident}: 24 months"],
            "links": [], "evidence": {"chunks": list(chunks), "catalog_version": "cat-1"}}


CATALOG = [term("doc:warranty", "corrected"), term("doc:proposed", "proposed"), term("doc:candidate", "candidate"),
           term("doc:rejected", "rejected")]
DOCS = {
    "value_types": [{"name": "MonthCount", "extends": "Integer"}],
    "entities": [
        {"name": "Warranty", "identify_by": ["document"], "relationships": [
            {"name": "document", "value_type": "String", "concept": None},
            {"name": "months", "value_type": "MonthCount", "concept": "doc:warranty"},
            {"name": "for_customer", "entity": "Customer", "concept": None},
            {"name": "by_proposed", "value_type": "MonthCount", "concept": "doc:proposed"},
            {"name": "by_candidate", "value_type": "MonthCount", "concept": "doc:candidate"},
            {"name": "by_rejected", "value_type": "MonthCount", "concept": "doc:rejected"}]},
        {"name": "Claim", "identify_by": ["document"], "relationships": [
            {"name": "document", "value_type": "String", "concept": "doc:proposed"}]},
        {"name": "Agreement", "identify_by": ["document"], "relationships": [   # a given entity type: nothing is added to it
            {"name": "extra", "value_type": "String", "concept": None}]}],
    "attach": [],
    "rules": [{"kind": "value", "relationship": "SalesOrder.tax", "expression": "SalesOrder.tax == SalesOrder.freight",
               "source": "concept:doc:warranty", "description": "x"}]}


def given(tmp_path):
    """The synthetic foundation with instructions, relationship and value synonyms and a relationship without
    multiplicity."""
    f = write_foundation(tmp_path / "f")
    onto = copy.deepcopy(f.ontology)
    onto["ai_context"] = copy.deepcopy(GIVEN_CONTEXT)
    del next(r for c in onto["ontology"] if c["concept"] == "Customer" for r in c["relationships"]
             if r["name"] == "account_number")["multiplicity"]
    return fd.Foundation(onto, f.mapping)


def syn_that_overreaches(payload):
    out = synonyms_for(payload["elements"])
    out["instructions"] = "REPLACED"
    out["concept_synonyms"].update({"SalesOrder": ["x"], "Customer": ["y"]})
    out["relationship_synonyms"]["SalesOrder.subtotal"] = ["z"]
    return out


def stage(tmp_path, catalog=CATALOG, docs=DOCS, syn=syn_that_overreaches):
    f = given(tmp_path)
    chat = FakeChat(entity={}, docs=docs, syn=syn)
    return f, chat, on.build_ontology("manufacturing", MODEL, catalog, chat, "skeleton", foundation=f)


def dump(x):
    return json.dumps(x, ensure_ascii=False)


def test_b1_every_given_element_the_instructions_and_every_given_term_come_out_unchanged(tmp_path):
    f, chat, out = stage(tmp_path)
    assert out["status"] == "accepted", out["errors"]
    made = {c["concept"]: c for c in out["ontology"]["ontology"]}
    for c in f.ontology["ontology"]:
        assert dump(made[c["concept"]]) == dump(c), c["concept"]       # also: no multiplicity set, no rule set, no relationship added
    ctx, was = out["ontology"]["ai_context"], f.ontology["ai_context"]
    assert ctx["instructions"] == was["instructions"]
    for group in ("concept_synonyms", "relationship_synonyms", "value_synonyms"):
        assert all(dump(ctx[group][k]) == dump(v) for k, v in was[group].items()), group
    assert "Warranty" in ctx["concept_synonyms"] and "Warranty.months" in ctx["relationship_synonyms"]   # terms for what was added
    asked = [e["name"] for c in chat.calls if c["task"] == "ontology-synonyms" for e in c["elements"]]
    assert asked and not {"SalesOrder", "Customer", "SalesOrder.subtotal", "Amount"} & set(asked)   # nothing asked about given elements
    assert out["model_mapping"] == f.mapping
    assert on.check_documents(out["ontology"], out["model_mapping"], out["evidence_mapping"], MODEL,
                              [c for c in CATALOG if c["status"] == "corrected"]) == []


def test_b2_only_an_approved_concept_adds_and_each_addition_names_its_concepts(tmp_path):
    f, chat, out = stage(tmp_path)
    added = {a["element"]: a for a in out["evidence_mapping"]["added_elements"]}
    assert set(added) == {"Warranty", "Warranty.document", "Warranty.months", "Warranty.for_customer", "MonthCount"}
    assert added["Warranty"]["concepts"] == ["doc:warranty"] and added["Warranty.months"]["concepts"] == ["doc:warranty"]
    assert added["MonthCount"]["concepts"] == ["doc:warranty"]
    text = dump(out["ontology"]) + dump(out["evidence_mapping"]["evidence_mappings"])
    for name in ("doc:proposed", "doc:candidate", "doc:rejected", "by_proposed", "by_candidate", "by_rejected", "Claim"):
        assert name not in text, name
    payloads = dump([c for c in chat.calls if c["task"] != "ontology-synonyms"])
    assert "doc:proposed" not in payloads and "doc:candidate" not in payloads and "doc:rejected" not in payloads


def test_b3_without_an_approved_concept_there_is_no_model_call_and_no_addition(tmp_path):
    f, chat, out = stage(tmp_path, catalog=[c for c in CATALOG if c["status"] != "corrected"])
    assert chat.calls == []
    assert out["status"] == "empty" and "approved" in out["reason"] and "ontology" not in out and out["errors"] == []


def test_b4_an_added_link_is_stated_when_a_passage_is_behind_it_and_structure_otherwise(tmp_path):
    f, chat, out = stage(tmp_path)
    added = {a["element"]: a for a in out["evidence_mapping"]["added_elements"]}
    assert (added["Warranty.months"]["mark"], added["Warranty.months"]["passages"]) == ("stated", ["c7"])
    assert (added["Warranty.document"]["mark"], added["Warranty.for_customer"]["mark"]) == ("structure", "structure")
    assert "mark" not in added["Warranty"] and "mark" not in added["MonthCount"]
    # the marks are our own extension: the ontology file itself carries none
    assert "stated" not in dump(out["ontology"]) and "structure" not in dump(out["ontology"])


def test_a_concept_approved_by_a_correction_row_feeds_the_stage(tmp_path):
    f = given(tmp_path)
    chat = FakeChat(entity={}, docs=DOCS)
    result = {"concepts": [term("doc:warranty", "proposed"), term("doc:other", "proposed")]}
    corrections = {("concept", "doc:warranty"): [{"patch": {"status": "corrected"}, "actor": "admin", "revision": 1, "at": "2026-11-28T10:00:00Z"}]}
    env = {"V2_ONTOLOGY": "1", "V2_FOUNDATION": "1"}
    import semantic_pipeline_v2.foundation as module
    module_load, module.load = module.load, lambda dataset, environ=None: f
    try:
        on.attach_to_catalog(result, "manufacturing", MODEL, chat, env, corrections)
    finally:
        module.load = module_load
    assert result["ontology"]["status"] == "accepted"
    assert {a["element"] for a in result["ontology"]["evidence_mapping"]["added_elements"]} >= {"Warranty.months"}


OSSIE = fd.Path.home() / "v2-work-durable/ossie-official"
OSSIE_PY = fd.Path.home() / "v2-work-durable/venv-ossie/bin/python"


@pytest.mark.skipif(not (OSSIE / "validation/validate.py").is_file() or not OSSIE_PY.is_file(),
                    reason="needs the official Apache Ossie checkout and its venv (opt-in)")
def test_b5_the_produced_files_pass_the_official_validator(tmp_path):
    import subprocess
    f, chat, out = stage(tmp_path)
    for path, schema in zip(on.export(out, tmp_path / "out", "manufacturing")[:2], ("ontology/ontology.json", "ontology/mapping.json")):
        run = subprocess.run([str(OSSIE_PY), str(OSSIE / "validation/validate.py"), str(path), "--schema", str(OSSIE / schema)],
                             capture_output=True, text=True)
        assert run.returncode == 0 and "PASSED" in run.stdout, run.stdout + run.stderr


# ---------------------------------------------------------------- the read and download routes (CG-B6, CG-B9)

def stored(mark_hidden=True):
    """A stored ontology document of catalog version cat-1: Customer is given, Warranty and Adverse are added."""
    rel = lambda name, target, mark=None: {"name": name, "roles": [{"concept": target}], "multiplicity": "ManyToOne"}
    onto = {"version": on.VERSION, "name": "financial-services_ontology", "ontology": [
        {"concept": "Customer", "type": "EntityType", "identify_by": ["id"], "relationships": [rel("id", "Integer")]},
        {"concept": "Amount", "type": "ValueType", "extends": ["Decimal"]},
        {"concept": "Warranty", "type": "EntityType", "identify_by": ["document"], "relationships": [
            rel("document", "String"), rel("for_customer", "Customer"), rel("months", "Amount"), rel("about_adverse", "Adverse")]},
        {"concept": "Adverse", "type": "EntityType", "identify_by": ["document"], "relationships": [
            rel("document", "String"), rel("note", "String")]}]}
    added = [{"element": "Warranty", "kind": "entity_type", "concepts": ["open"]},
             {"element": "Warranty.document", "kind": "relationship", "concepts": [], "mark": "structure", "passages": []},
             {"element": "Warranty.for_customer", "kind": "relationship", "concepts": [], "mark": "structure", "passages": []},
             {"element": "Warranty.months", "kind": "relationship", "concepts": ["open"], "mark": "stated", "passages": ["c-open"]},
             {"element": "Warranty.about_adverse", "kind": "relationship", "concepts": [], "mark": "structure", "passages": []},
             {"element": "Adverse", "kind": "entity_type", "concepts": ["hidden"]},
             {"element": "Adverse.document", "kind": "relationship", "concepts": [], "mark": "structure", "passages": []},
             {"element": "Adverse.note", "kind": "relationship", "concepts": ["hidden"], "mark": "stated", "passages": ["c-hid"]}]
    return {"ontology": onto, "model_mapping": {"version": on.VERSION, "name": "m", "concept_mappings": []},
            "evidence_mapping": {"version": on.VERSION, "name": "e", "evidence_mappings": [], "added_elements": added}}


def test_b6_the_read_route_marks_given_and_added_and_a_restricted_reader_loses_what_it_may_not_read(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_FOUNDATION", "1")
    query = "?" + urlencode({"dataset": DATASET})
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed(database)
        none = call("GET", "/api/catalog-ontology" + query)
        assert none[0] == 200 and none[1]["status"] == "none" and none[1]["entityTypes"] == []
        assert none[1]["canDownload"] is False       # live check of 28 November: the page asked for a field the route never sent
        monkeypatch.delenv("V2_FOUNDATION")          # a dataset with no given ontology says so
        assert call("GET", "/api/catalog-ontology" + query)[1]["status"] == "no-foundation"
        monkeypatch.setenv("V2_FOUNDATION", "1")
        SemanticStore(database).write_ontology(DATASET, "cat-1", stored())
        status, body = call("GET", "/api/catalog-ontology" + query)
        assert status == 200 and body["status"] == "accepted" and body["version"] == "cat-1" and body["canDownload"] is True
        kinds = {e["name"]: e["mark"] for e in body["entityTypes"]}
        assert kinds == {"Customer": "given", "Warranty": "added", "Adverse": "added"}
        warranty = next(e for e in body["entityTypes"] if e["name"] == "Warranty")
        links = {r["name"]: r for r in warranty["relationships"]}
        assert (links["months"]["mark"], links["months"]["basis"], links["months"]["concepts"]) == ("added", "stated", ["open"])
        assert links["months"]["evidence"][0]["chunkId"] == "c-open" and links["for_customer"]["basis"] == "structure"
        assert body["counts"] == {"givenEntityTypes": 1, "addedEntityTypes": 2, "addedLinks": 6, "statedLinks": 2,
                                  "structureLinks": 4, "addedValueTypes": 0}
        assert next(e for e in body["entityTypes"] if e["name"] == "Customer")["relationships"][0]["mark"] == "given"
        assert call("GET", "/api/catalog-ontology?dataset=nope")[0] == 403
        assert call("GET", "/api/catalog-ontology")[0] == 400
        restricted = session(call, "finance_restricted")
        seen = call("GET", "/api/catalog-ontology" + query, headers=restricted)[1]
        assert {e["name"] for e in seen["entityTypes"]} == {"Customer", "Warranty"}
        assert "c-hid" not in str(seen) and "Adverse" not in str(seen) and seen["counts"]["addedEntityTypes"] == 1
        assert seen["canDownload"] is False          # the download route refuses this account, so the page offers no file
        assert call("GET", "/api/catalog-ontology" + query, headers=session(call, "finance_reader"))[0] == 200


def test_b6_a_rejected_and_an_empty_build_say_why(tmp_path):
    query = "?" + urlencode({"dataset": DATASET})
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed(database)
        store = SemanticStore(database)
        store.write_ontology(DATASET, "cat-1", {"status": "rejected", "errors": ["a: b"], "reason": "the ontology failed its checks"})
        body = call("GET", "/api/catalog-ontology" + query)[1]
        assert body["status"] == "rejected" and body["reasons"] == ["a: b"] and body["entityTypes"] == [] and body["canDownload"] is False
        store.write_ontology(DATASET, "cat-1", {"status": "empty", "errors": [], "reason": "No concept is approved."}, replace=True)
        body = call("GET", "/api/catalog-ontology" + query)[1]
        assert body["status"] == "empty" and body["reasons"] == ["No concept is approved."]


def test_b9_three_files_download_as_valid_yaml_equal_to_the_stored_ontology(tmp_path):
    base = "/api/catalog-ontology/download?"
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed(database)
        assert call("GET", base + urlencode({"dataset": DATASET, "file": "ontology"}))[0] == 404          # nothing built yet
        document = stored()
        SemanticStore(database).write_ontology(DATASET, "cat-1", document)
        for name, key in (("ontology", "ontology"), ("model-mapping", "model_mapping"), ("evidence-mapping", "evidence_mapping")):
            status, data, headers = call("GET", base + urlencode({"dataset": DATASET, "file": name}), include_headers=True)
            assert status == 200 and dict(headers)["Cache-Control"] == "no-store", name
            assert yaml.safe_load(data) == json.loads(json.dumps(document[key])), name
        assert call("GET", base + urlencode({"dataset": DATASET, "file": "other"}))[0] == 400
        assert call("GET", base + urlencode({"dataset": DATASET, "file": "ontology"}), headers=session(call, "finance_reader"))[0] == 200
        # an account that may not read every source gets none of the files: they name the passages and concepts
        assert call("GET", base + urlencode({"dataset": DATASET, "file": "ontology"}), headers=session(call, "finance_restricted"))[0] == 403


# ---------------------------------------------------------------- catalog read: gate and entity type (CG-A6, CG-A7)

def test_a6_a7_the_catalog_read_gives_each_concept_its_gate_and_its_entity_type(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_FOUNDATION", "1")
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    query = "?" + urlencode({"dataset": DATASET})
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed_gated(database)
        concepts = {c["id"]: c for c in call("GET", "/api/catalog" + query)[1]["concepts"]}
        assert concepts["anchored"]["entityType"] == "Customer"
        assert concepts["waits"]["entityType"] == "Account"
        assert concepts["nowhere"]["entityType"] is None
        g = concepts["waits"]["gate"]
        assert (g["documents"], g["minimum"], g["attaches"], g["waits"]) == (2, 3, "Account", "recurs in 2 of 3 documents")
        assert concepts["nowhere"]["gate"]["attaches"] is None and "attaches to nothing" in concepts["nowhere"]["gate"]["waits"]


def test_a7_without_a_foundation_no_concept_has_an_entity_type(tmp_path, monkeypatch):
    monkeypatch.delenv("V2_FOUNDATION", raising=False)
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed_gated(database)
        concepts = call("GET", "/api/catalog?" + urlencode({"dataset": DATASET}))[1]["concepts"]
        assert concepts and all(c["entityType"] is None for c in concepts)


# ---------------------------------------------------------------- the stage sees approvals when the catalog is built

def test_the_catalog_build_hands_the_approvals_to_the_stage_and_confirm_stores_what_the_stage_made(tmp_path, monkeypatch):
    from semantic_pipeline_v2 import concept_catalog
    from semantic_pipeline_v2.workspace_server import import_models
    from test_catalog_build import Chat, Embedder, ingest
    monkeypatch.setenv("V2_ONTOLOGY", "1")
    seen = {}

    def build(dataset, chunks, records, chat, embedder, *, now=None, previous=None, corrections=None):
        seen["corrections"] = corrections
        return {"version": "cat-x", "stats": {}, "concepts": [{"id": "c1", "label": "Fake", "origin": "document", "status": "proposed",
                                                              "links": [], "evidence": {"chunks": []}}],
                "ontology": {"status": "empty", "errors": [], "reason": "No concept is approved."}}

    monkeypatch.setattr(concept_catalog, "build_from_links", build)
    with review_database(tmp_path / "state", pg_bin()) as database:
        import_models(database, say=lambda m: None)
        ingest(tmp_path, database)
        with running_server(database, evidence_dir=tmp_path / "evidence", chunk_embedder=Embedder(), catalog_chat=Chat()) as call:
            assert call("POST", "/api/catalog-correction", {"dataset": DATASET, "kind": "concept", "conceptId": "c1",
                                                            "patch": {"status": "corrected"}})[0] == 400   # not in the catalog yet
            body = {"dataset": DATASET}
            assert call("POST", "/api/catalog/build/preview", body)[0] == 200
            assert call("POST", "/api/catalog/build/confirm", {**body, "version": "cat-x"})[0] == 200
            store = SemanticStore(database)
            assert store.read_ontology(DATASET, "cat-x") == {"status": "empty", "errors": [], "reason": "No concept is approved."}
            assert call("POST", "/api/catalog-correction", {"dataset": DATASET, "kind": "concept", "conceptId": "c1",
                                                            "patch": {"status": "corrected"}})[0] == 200
            assert call("POST", "/api/catalog/build/preview", body)[0] == 200
            assert ("concept", "c1") in seen["corrections"]
            assert call("POST", "/api/catalog/build/confirm", {**body, "version": "cat-x"})[0] == 200


# ---------------------------------------------------------------- Ask keeps its own switch (CG-B12, CG-B13)

def test_b12_b13_ask_reads_a_released_ontology_only_when_its_own_switch_is_set(tmp_path, monkeypatch):
    from semantic_pipeline_v2 import ask_agent, workspace_server
    from semantic_pipeline_v2.ask_agent import loop
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from semantic_pipeline_v2.publish import Releases
    from semantic_pipeline_v2.workspace import load_workspace
    from test_ask_agent_loop import _release
    from test_answer_plan import FIN, Index
    with review_database(tmp_path / "state", pg_bin()) as database:
        _release(database, FIN, "first")
        seen = []
        monkeypatch.setattr(loop, "run", lambda s, text, history, resume=None: seen.append(s.ontology) or
                            {"kind": "refuse", "reason": "stop", "usage": {}})
        ws = load_workspace(FIN)
        server = SimpleNamespace(review_store=None, chunk_index=Index({}), evidence_links=None, chunk_embedder=None,
                                 releases=Releases(database), answer_details=SimpleNamespace(register=lambda r, d, p: r))
        req = SimpleNamespace(server=server, workspace_payload=lambda *a, **k: {"datasets": [ws]}, masked=lambda v: v)
        who = {"id": "p", "role": "admin", "datasets": [FIN], "withheld": []}
        monkeypatch.setattr(workspace_server, "entity_keys_of", lambda *_: EntityKeys(ws))
        monkeypatch.setenv("V2_ONTOLOGY", "1")
        monkeypatch.delenv("V2_ASK_ONTOLOGY", raising=False)
        without = ask_agent.answer(req, who, None, FIN, "How many customers?", [])
        monkeypatch.setenv("V2_ASK_ONTOLOGY", "1")
        with_it = ask_agent.answer(req, who, None, FIN, "How many customers?", [])
        assert seen[0] is None and "ontology" not in without["agent"] and "ontology" not in without["agent"]["usage"]
        assert seen[1]["ontology"]["name"] == "first" and with_it["agent"]["ontology"]["release"] == 1


def test_an_added_value_type_never_names_a_withheld_concept():
    # review of 28 November: the value type branch returned its concept ids unfiltered
    from semantic_pipeline_v2.ontology_view import catalog_ontology_view
    doc = {"ontology": {"ontology": [{"concept": "MonthCount", "type": "ValueType", "extends": ["Integer"]},
                                     {"concept": "HiddenOnly", "type": "ValueType", "extends": ["Integer"]}]},
           "evidence_mapping": {"added_elements": [{"element": "MonthCount", "kind": "value_type", "concepts": ["open", "hidden"]},
                                                   {"element": "HiddenOnly", "kind": "value_type", "concepts": ["hidden"]}]}}
    seen = catalog_ontology_view(doc, {"open": {"evidenceDetail": []}}, False)
    assert seen["valueTypes"] == [{"name": "MonthCount", "mark": "added", "concepts": ["open"]}] and "hidden" not in str(seen)
    assert seen["counts"]["addedValueTypes"] == 1
    whole = catalog_ontology_view(doc, {"open": {"evidenceDetail": []}, "hidden": {"evidenceDetail": []}}, True)
    assert [v["concepts"] for v in whole["valueTypes"]] == [["open", "hidden"], ["hidden"]]


def test_the_stage_raises_the_reply_limits_for_its_own_calls_and_puts_them_back(tmp_path):
    # live finding of 28 November on the demo server: in the catalog build the document step's reply was cut by the
    # build client's token limit (finish_reason length), retried five times, and every concept came back "no usable reply"
    f = given(tmp_path)
    seen = []

    class Live(FakeChat):
        max_tokens, timeout = 6000, 90

        def complete(self, system, user):
            seen.append((self.max_tokens, self.timeout, wrapped.deadline))
            return super().complete(system, user)

    class Wrapped:                                  # the shape of concept_catalog.Retrying
        def __init__(self, live):
            self.live, self.deadline = live, 120

        def complete(self, system, user):
            return self.live.complete(system, user)

    wrapped = Wrapped(Live(entity={}, docs=DOCS))

    class Routed:                                   # the shape of concept_catalog.RoutedChat, which the server's build passes
        def __init__(self, catalog):
            self.induction, self.catalog = object(), catalog

        def complete(self, system, user):
            return self.catalog.complete(system, user)

    result = {"concepts": [term("doc:warranty", "corrected")]}
    import semantic_pipeline_v2.foundation as module
    module_load, module.load = module.load, lambda dataset, environ=None: f
    try:
        on.attach_to_catalog(result, "manufacturing", MODEL, Routed(wrapped), {"V2_ONTOLOGY": "1", "V2_FOUNDATION": "1"})
    finally:
        module.load = module_load
    assert result["ontology"]["status"] == "accepted" and seen
    assert set(seen) == {(on.MAX_TOKENS, on.TIMEOUT, on.TIMEOUT + 30)}
    assert (wrapped.live.max_tokens, wrapped.live.timeout, wrapped.deadline) == (6000, 90, 120)
