"""Approve all (2026-11-22): one request approves a listed set of evidence links or concepts in one transaction, with
the same checks as a single correction. Admin only; rejected items are never touched; a second click changes nothing."""

import json
from urllib.parse import urlencode

import pytest

from semantic_pipeline_v2.evidence_links import EvidenceLinks
from semantic_pipeline_v2.workspace import review_database
from semantic_pipeline_v2.semantic_store import SemanticStore
from test_catalog_graph import DATASET, OPEN, link, pg_bin, seed, session
from test_workspace import running_server

ROUTE = "/api/catalog-correction/approve-all"


def test_approve_all_links_and_concepts(tmp_path):
    query = "?" + urlencode({"dataset": DATASET})
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition = seed(database)
        EvidenceLinks(database).replace(DATASET, OPEN, [
            link("c-open", OPEN, definition, "Customer owes 9 days"), link("c-two", OPEN, definition, "Second clause"),
            link("c-rej", OPEN, definition, "Rejected clause")])
        assert call("POST", "/api/catalog-correction", {"dataset": DATASET, "kind": "evidence_link", "chunkId": "c-rej",
                                                         "definitionId": definition, "patch": {"status": "rejected"}})[0] == 200
        assert call("POST", "/api/catalog-correction", {"dataset": DATASET, "kind": "concept", "conceptId": "mixed",
                                                         "patch": {"status": "rejected"}})[0] == 200
        items = [{"chunkId": c, "definitionId": definition} for c in ("c-open", "c-two", "c-rej")]
        body = {"dataset": DATASET, "kind": "evidence_link", "items": items}
        # a malformed or unknown item changes nothing
        assert call("POST", ROUTE, {**body, "items": items + [{"chunkId": "zzz", "definitionId": definition}]})[0] == 400
        assert call("POST", ROUTE, {**body, "kind": "concept_link"})[0] == 400
        assert call("POST", ROUTE, {**body, "items": "all"})[0] == 400
        status, out = call("POST", ROUTE, body)
        assert status == 200 and out["approved"] == 2 and out["skipped"] == {"rejected": 1, "approved": 0}
        links = call("GET", "/api/evidence-links?" + urlencode({"dataset": DATASET, "sourceId": OPEN}))[1]["links"]
        assert {k["chunk_id"]: k["status"] for k in links} == {"c-open": "corrected", "c-two": "corrected", "c-rej": "rejected"}
        status, again = call("POST", ROUTE, body)          # idempotent: nothing new is written
        assert status == 200 and again["approved"] == 0 and again["skipped"] == {"rejected": 1, "approved": 2}
        concepts = {"dataset": DATASET, "kind": "concept", "items": ["open", "hidden", "mixed"]}
        status, out = call("POST", ROUTE, concepts)
        assert status == 200 and out["approved"] == 2 and out["skipped"]["rejected"] == 1
        read = {c["id"]: c["status"] for c in call("GET", "/api/catalog" + query)[1]["concepts"]}
        assert read == {"open": "corrected", "hidden": "corrected", "mixed": "rejected"}
        # a reader gets 403; so does an admin-gated request from a restricted account
        assert call("POST", ROUTE, body, session(call, "finance_reader"))[0] == 403
        restricted = session(call, "finance_restricted")
        assert call("POST", ROUTE, {**body, "items": [{"chunkId": "c-hid", "definitionId": definition}]}, restricted)[0] == 403
    # the approvals are correction rows: they survive a restart and overlay the pipeline records, as one approval does
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        read = {c["id"]: c["status"] for c in call("GET", "/api/catalog" + query)[1]["concepts"]}
        assert read["open"] == "corrected" and read["mixed"] == "rejected"
        assert EvidenceLinks(database).read(DATASET, OPEN)[0]["status"] == "proposed"


def test_approve_all_approves_identity_links_by_default(tmp_path, monkeypatch):
    # user decision of 28 November 2026: approve them all for now; the one-by-one rule stays behind a switch
    monkeypatch.delenv("V2_IDENTITY_ONE_BY_ONE", raising=False)
    f = "financial-services:definition:finance_workbook_demo/field/"
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed(database)
        EvidenceLinks(database).replace(DATASET, OPEN, [link("c-own", OPEN, f + "Customers/CustomerID", "CUST00003")])
        items = [{"chunkId": "c-own", "definitionId": f + "Customers/CustomerID"}]
        status, out = call("POST", ROUTE, {"dataset": DATASET, "kind": "evidence_link", "items": items})
        assert status == 200 and out["approved"] == 1 and out["skipped"] == {"rejected": 0, "approved": 0}
        links = call("GET", "/api/evidence-links?" + urlencode({"dataset": DATASET, "sourceId": OPEN}))[1]["links"]
        assert [k["status"] for k in links] == ["corrected"]


def test_approve_all_skips_identity_links_and_one_by_one_still_works(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_IDENTITY_ONE_BY_ONE", "1")
    f = "financial-services:definition:finance_workbook_demo/field/"
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition = seed(database)
        key = {"key": "Customers.CustomerID=CUST00003", "how": "inherited"}
        EvidenceLinks(database).replace(DATASET, OPEN, [
            link("c-plain", OPEN, definition, "Customer owes 9 days"),
            link("c-own", OPEN, f + "Customers/CustomerID", "CUST00003"),                         # the definition asks for it
            link("c-marked", OPEN, definition, "marked", notes={"identityReview": "r"}),          # a mark or a carried key is no identity
            link("c-carries", OPEN, definition, "carries", entity_keys=[key])])                   # decision by itself
        items = [{"chunkId": c, "definitionId": f + "Customers/CustomerID" if c == "c-own" else definition}
                 for c in ("c-plain", "c-own", "c-marked", "c-carries")]
        status, out = call("POST", ROUTE, {"dataset": DATASET, "kind": "evidence_link", "items": items})
        assert status == 200 and out["approved"] == 3
        assert out["skipped"] == {"rejected": 0, "approved": 0, "identity": 1}
        assert call("POST", "/api/catalog-correction", {"dataset": DATASET, "kind": "evidence_link", **items[1],
                                                        "patch": {"status": "corrected"}})[0] == 200
        links = call("GET", "/api/evidence-links?" + urlencode({"dataset": DATASET, "sourceId": OPEN}))[1]["links"]
        assert {k["chunk_id"]: k["status"] for k in links} == {
            "c-plain": "corrected", "c-own": "corrected", "c-marked": "corrected", "c-carries": "corrected"}


# ---------------------------------------------------------------- the identity approval (2026-11-25)

KEY = "Customers.CustomerID=CUST00003"


def stated(chunk, definition, how="stated", **extra):
    return link(chunk, OPEN, definition, f"Customer CUST00003, passage {chunk}", entity_keys=[{"key": KEY, "how": how}], **extra)


def correct(call, chunk, definition, patch, session_=None, **extra):
    body = {"dataset": DATASET, "kind": "evidence_link", "chunkId": chunk, "definitionId": definition, "patch": patch, **extra}
    return call("POST", "/api/catalog-correction", body, *([session_] if session_ else []))


def served(call):
    links = call("GET", "/api/evidence-links?" + urlencode({"dataset": DATASET, "sourceId": OPEN}))[1]["links"]
    return {k["chunk_id"]: (k["status"], (k.get("notes") or {}).get("identityApproved")) for k in links}


def test_identity_approval_is_its_own_decision(tmp_path):
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition = seed(database)
        store = EvidenceLinks(database)
        store.replace(DATASET, OPEN, [stated("c-st", definition), stated("c-inh", definition, "inherited"),
                                      stated("c-der", definition, "derived"), stated("c-ord", definition),
                                      stated("c-rej", definition)])
        # the page reads the export: it names the stated identity keys a person may approve, and no other
        rows = call("GET", "/api/evidence-links/export?" + urlencode({"dataset": DATASET}))[1]
        rows = rows if isinstance(rows, list) else [json.loads(x) for x in (rows.decode() if isinstance(rows, bytes) else rows).splitlines()]
        assert {k["chunk_id"]: k.get("identityKeys") for k in rows if k["chunk_id"] in ("c-st", "c-inh")} == {"c-st": [KEY], "c-inh": None}
        # an ordinary approval, an edit and approve-all never set it
        assert correct(call, "c-ord", definition, {"status": "corrected"})[0] == 200
        assert correct(call, "c-ord", definition, {"statedValue": "8"})[0] == 200
        status, out = call("POST", ROUTE, {"dataset": DATASET, "kind": "evidence_link",
                                           "items": [{"chunkId": c, "definitionId": definition} for c in ("c-ord", "c-inh")]})
        assert status == 200 and out["approved"] == 1
        assert all(v is None for _, v in served(call).values())
        # refused: inherited, derived, another key, a malformed value, together with another decision, a reader
        for chunk in ("c-inh", "c-der"):
            assert correct(call, chunk, definition, {"identityApproved": KEY})[0] == 400
        for bad in ("Customers.CustomerID=CUST00009", "", 3, ["x"]):
            assert correct(call, "c-st", definition, {"identityApproved": bad})[0] == 400
        assert correct(call, "c-st", definition, {"identityApproved": KEY, "status": "corrected"})[0] == 400
        # accepted on a stated key; it does not approve the link itself; undo reverses it
        assert correct(call, "c-st", definition, {"identityApproved": KEY})[0] == 200
        assert served(call)["c-st"] == ("proposed", KEY)
        assert correct(call, "c-st", definition, {"identityApproved": None})[0] == 200
        assert served(call)["c-st"] == ("proposed", None)
        # a rejected link carries no identity approval
        assert correct(call, "c-rej", definition, {"identityApproved": KEY})[0] == 200
        assert correct(call, "c-rej", definition, {"status": "rejected"})[0] == 200
        assert served(call)["c-rej"] == ("rejected", None)
        # re-processing: kept while the passage still states the key, gone when it does not
        assert correct(call, "c-st", definition, {"identityApproved": KEY})[0] == 200
        store.replace(DATASET, OPEN, [stated("c-st", definition)])
        assert served(call)["c-st"] == ("proposed", KEY)
        store.replace(DATASET, OPEN, [stated("c-st", definition, "inherited")])
        assert served(call)["c-st"] == ("proposed", None)
        assert correct(call, "c-st", definition, {"identityApproved": KEY}, session(call, "finance_reader"))[0] == 403


def test_identity_approval_leaves_other_readers_of_the_corrections_unchanged():
    from semantic_pipeline_v2.catalog_api import apply_links
    from semantic_pipeline_v2.publish import link_corrections
    import json
    key = ("evidence_link", json.dumps(["c", "d"]))
    row = lambda n, patch: {"patch": patch, "actor": "a", "at": "t", "revision": n}  # noqa: E731
    one = {"chunk_id": "c", "definition_id": "d", "status": "proposed", "actor": "pipeline", "notes": {}, "entity_keys": [{"key": KEY, "how": "stated"}],
           "span": {"text": "Customer CUST00003."}}
    [k] = apply_links([one], {key: [row(1, {"identityApproved": KEY})]})
    assert (k["status"], k["actor"], k["notes"]["identityApproved"]) == ("proposed", "pipeline", KEY) and "changed" not in k
    assert k["notes"]["identityApprovedBy"] == {"actor": "a", "at": "t", "revision": 1}
    [k] = apply_links([one], {key: [row(1, {"status": "corrected"}), row(2, {"identityApproved": KEY})]})
    assert (k["status"], k["changed"], k["revision"]) == ("corrected", [], 1)
    # a release carries no identity decision
    assert link_corrections({key: [row(1, {"identityApproved": KEY})]}, {"c": ("s", "r")}, lambda s: True) == []
    [r] = link_corrections({key: [row(1, {"status": "corrected"}), row(2, {"identityApproved": KEY})]}, {"c": ("s", "r")}, lambda s: True)
    assert r["patch"] == {"status": "corrected"} and r["revision"] == 1


def test_identity_approval_needs_the_literal_key_in_the_passage(tmp_path):
    texts = {"c-lit": "Customer CUST00003 signed.", "c-zh": "客户CUST00003签署。", "c-form": "Customer CUST-00003 signed.",
             "c-title": "The customer signed.", "c-long": "Customer CUST000031 signed.", "c-tail": "Account CUST00003-2 signed.",
             "c-case": "Customer cust00003 signed.", "c-call": "My ID is CUST00003."}
    fine = {"c-lit", "c-zh", "c-call"}
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition, store = seed(database), EvidenceLinks(database)
        rows = lambda t: [link(c, OPEN, definition, text, entity_keys=[{"key": KEY, "how": "stated"}])  # noqa: E731
                          for c, text in t.items()]
        store.replace(DATASET, OPEN, rows(texts))
        for chunk in texts:
            assert correct(call, chunk, definition, {"identityApproved": KEY})[0] == (200 if chunk in fine else 400), chunk
        got = call("GET", "/api/evidence-links?" + urlencode({"dataset": DATASET, "sourceId": OPEN}))[1]["links"]
        assert {k["chunk_id"] for k in got if k.get("identityKeys")} == fine
        assert {c for c, (_, v) in served(call).items() if v} == fine
        store.replace(DATASET, OPEN, rows({**texts, "c-lit": "Customer CUST-00003 signed."}))   # counted on every read
        assert {c for c, (_, v) in served(call).items() if v} == fine - {"c-lit"}


# ---------------------------------------------------------------- per-link approval and record groups (2026-11-27)

def test_approve_all_decides_each_record_group_and_never_reapproves_a_removal(tmp_path):
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition = seed(database)
        EvidenceLinks(database).replace(DATASET, OPEN, [
            link(c, OPEN, definition, "Two records: 46.80 and 879.90", stated_value=v, record_group=g)
            for c in ("c-ab", "c-rx") for v, g in (("46.80", "T#1"), ("879.90", "T#2"))])
        # c-ab: record 1 approved on its card; c-rx: record 1 removed on its card
        assert correct(call, "c-ab", definition, {"status": "corrected"}, recordGroup="T#1")[0] == 200
        assert correct(call, "c-rx", definition, {"status": "rejected"}, recordGroup="T#1")[0] == 200
        # the page lists the two proposed records, one item each
        items = [{"chunkId": c, "definitionId": definition} for c in ("c-ab", "c-rx")]
        status, out = call("POST", ROUTE, {"dataset": DATASET, "kind": "evidence_link", "items": items})
        assert status == 200 and out["approved"] == 2 and len(out["revisions"]) == 2, out
        assert out["skipped"] == {"rejected": 1, "approved": 1}, out
        links = call("GET", "/api/evidence-links?" + urlencode({"dataset": DATASET, "sourceId": OPEN}))[1]["links"]
        assert {(k["chunk_id"], k["record_group"]): k["status"] for k in links} == {
            ("c-ab", "T#1"): "corrected", ("c-ab", "T#2"): "corrected",
            ("c-rx", "T#1"): "rejected", ("c-rx", "T#2"): "corrected"}
        status, again = call("POST", ROUTE, {"dataset": DATASET, "kind": "evidence_link", "items": items})
        assert status == 200 and again["approved"] == 0 and again["revisions"] == []


def test_one_approval_of_a_removed_link_is_a_conflict_and_writes_nothing(tmp_path):
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition = seed(database)
        EvidenceLinks(database).replace(DATASET, OPEN, [link("c-gone", OPEN, definition, "Removed by another reviewer"),
                                                        link("c-kept", OPEN, definition, "Still proposed")])
        assert correct(call, "c-gone", definition, {"status": "rejected"})[0] == 200
        before = served(call)
        status, out = correct(call, "c-gone", definition, {"status": "corrected"})
        assert status == 409 and set(out) == {"error"} and "removed" in out["error"], out
        assert served(call) == before and before["c-gone"][0] == "rejected"
        # Edit and Remove are unchanged; a proposed link is still approved one at a time
        assert correct(call, "c-gone", definition, {"statedValue": "8"})[0] == 200
        assert correct(call, "c-kept", definition, {"status": "corrected"})[0] == 200
        assert served(call)["c-kept"][0] == "corrected"


# ---------------------------------------------------------------- the gate override (2026-11-28, CG-A1, CG-A3 to CG-A5)

CUSTOMER_ID = "financial-services:definition:finance_workbook_demo/field/Customers/CustomerID"


def gated(ident, label, **extra):
    base = {"id": ident, "label": label, "definition": f"{label} definition", "synonyms": [], "examples": [], "origin": "document",
            "type": "measure", "unit": "days", "grain": None, "links": [], "evidence": {"catalog_version": "cat-1", "chunks": ["c-open"]},
            "status": "candidate", "actor": "pipeline-b"}
    return {**base, **extra}


def seed_gated(database, extra=()):
    seed(database)
    anchored = gated("anchored", "Customer id", origin="both", status="proposed", links=[
        {"definition_id": CUSTOMER_ID, "predicate": "exactMatch", "status": "proposed", "support": {"chunks": ["c-open"]}}])
    waits = gated("waits", "Waiting term", gate={"documents": 2, "attaches": "Account", "typed": "value with a unit", "passed": False,
                                                 "waits": "recurs in 2 of 3 documents", "builds_without_new_document": 0})
    nowhere = gated("nowhere", "Loose term", gate={"documents": 1, "attaches": None, "typed": "value with a unit", "passed": False,
                                                   "waits": "recurs in 1 of 3 documents; attaches to nothing", "builds_without_new_document": 0})
    SemanticStore(database).write_catalog(DATASET, "cat-2", [anchored, waits, nowhere, *extra])


def ask(call, body, who=None):
    return call("POST", ROUTE, {"dataset": DATASET, "kind": "concept", **body}, *([who] if who else []))


def read(call):
    return {c["id"]: c for c in call("GET", "/api/catalog?" + urlencode({"dataset": DATASET}))[1]["concepts"]}


def test_a1_approve_all_names_what_waited_and_approves_the_rest(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed_gated(database)
        status, out = ask(call, {"items": ["anchored", "waits", "nowhere"]})
        assert status == 200 and out["approved"] == 1 and out["skipped"]["waiting"] == 2
        assert [read(call)[k]["status"] for k in ("anchored", "waits", "nowhere")] == ["corrected", "candidate", "candidate"]
        assert "approvedBeforeGate" not in read(call)["anchored"]


def test_a3_an_admin_may_approve_waiting_candidates_and_the_mark_survives_a_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed_gated(database)
        status, out = ask(call, {"items": ["anchored", "waits", "nowhere"], "overrideGates": True})
        assert status == 200 and out["approved"] == 3 and "waiting" not in out["skipped"]
        got = read(call)
        assert got["anchored"]["status"] == "corrected" and "approvedBeforeGate" not in got["anchored"]
        for ident in ("waits", "nowhere"):
            mark = got[ident]["approvedBeforeGate"]
            assert got[ident]["status"] == "corrected" and mark["actor"] == "admin" and mark["at"]
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        got = read(call)
        assert got["waits"]["status"] == "corrected" and got["waits"]["approvedBeforeGate"]["actor"] == "admin"


@pytest.mark.parametrize("value", [1, "true", "True", None, [True], {"a": 1}, 0, "yes"])
def test_a4_the_override_is_the_literal_json_true_only(tmp_path, monkeypatch, value):
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed_gated(database)
        assert ask(call, {"items": ["waits"], "overrideGates": value})[0] == 400
        assert read(call)["waits"]["status"] == "candidate"


def test_a4_a_reader_is_refused_and_false_or_a_missing_field_leaves_the_rule_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed_gated(database)
        for body in ({"items": ["waits"], "overrideGates": False}, {"items": ["waits"]}):
            status, out = ask(call, body)
            assert status == 200 and out["approved"] == 0 and out["skipped"]["waiting"] == 1
        assert read(call)["waits"]["status"] == "candidate"
        assert ask(call, {"items": ["waits"], "overrideGates": True}, session(call, "finance_reader"))[0] == 403


def test_a5_a_single_approval_of_a_waiting_candidate_needs_the_override(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_CONCEPT_GATES", "1")
    one = {"dataset": DATASET, "kind": "concept", "conceptId": "waits", "patch": {"status": "corrected"}}
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        seed_gated(database)
        status, error = call("POST", "/api/catalog-correction", one)
        assert status == 400 and "waits" in error["error"]
        assert call("POST", "/api/catalog-correction", {**one, "overrideGates": "true"})[0] == 400
        assert read(call)["waits"]["status"] == "candidate"
        status, out = call("POST", "/api/catalog-correction", {**one, "overrideGates": True})
        assert status == 200 and out["revision"]
        got = read(call)["waits"]
        assert got["status"] == "corrected" and got["approvedBeforeGate"]["actor"] == "admin"
        # an edit approves too (as before), so it is marked the same; a rejection never is
        assert call("POST", "/api/catalog-correction", {**one, "conceptId": "nowhere", "overrideGates": True,
                                                        "patch": {"status": "rejected"}})[0] == 200
        assert "approvedBeforeGate" not in read(call)["nowhere"]
        assert call("POST", "/api/catalog-correction", {**one, "conceptId": "nowhere", "overrideGates": True}, session(call, "finance_reader"))[0] == 403


