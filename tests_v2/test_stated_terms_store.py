"""ST-1, ST-9 to ST-11 and the per-document run (plan 2026-12-09-v2-doc-db-summaries, Part S, task S2). Chat is scripted;
the database is a temporary PilotPostgres (set V2_PG_BIN)."""
import fcntl
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from semantic_pipeline_v2 import stated_terms as st
from semantic_pipeline_v2 import workspace_server
from semantic_pipeline_v2._pilot_postgres import PilotDatabaseError, PilotPostgres
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import review_database
from test_evidence_labeler import FixtureLabeler
from test_interpreter import LEAD, Scripted, ingest, lead_chat, principal_for
import test_uploads
from test_stated_terms import OFFER, QTY, Chat, term
from test_workspace import running_server

PASSAGES = [{"chunk_id": "c1", "source_revision": "a" * 64, "text": "客户至少采购8件，全年最低10件。"},
            {"chunk_id": "c2", "source_revision": "a" * 64, "text": "No numbers here."}]
SOURCE = {"id": "src:zh04", "title": "采购合同"}
SUBJECT = {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"}}


def pg_bin():
    value = os.environ.get("V2_PG_BIN")
    if not value:
        pytest.skip("set V2_PG_BIN for private PostgreSQL integration tests")
    return Path(value)


@pytest.fixture
def db(tmp_path):
    with PilotPostgres.start(pg_bin(), data_directory=tmp_path / "pgdata") as database:
        yield database


def table_exists(db):
    return bool(db.sql("SELECT to_regclass('v2_stated_terms');"))


def rows(db, where="TRUE"):
    return json.loads(db.sql(f"SELECT COALESCE(jsonb_agg(to_jsonb(t) ORDER BY term_id), '[]'::jsonb) FROM v2_stated_terms t WHERE {where};"))


def run(db, chat, **kw):
    args = dict(source=SOURCE, passages=PASSAGES, offer=OFFER, subject_keys=SUBJECT, lookup=lambda name: [])
    return st.run_document(db, chat, "manufacturing", **{**args, **kw})


# ---- run_document: candidates -> read_terms -> resolve_entities -> save_document --------------------------------------

def test_run_document_saves_terms_with_chunk_and_entity(db):
    chat = Chat({"terms": [term(passage="P1", value="8", period="2024"), term(passage="P1", value="10", about=QTY)]})
    chat.model = "m-1"
    out = run(db, chat)
    assert out["status"] == "saved" and out["kept"] == 2 and out["calls"] == 1 and len(chat.seen) == 1
    got = rows(db)
    assert [r["value"] for r in got] == ["8", "10"]
    assert {r["chunk_id"] for r in got} == {"c1"} and {r["source_revision"] for r in got} == {"a" * 64}
    assert got[0]["about"] == QTY and got[0]["bound"] == "at_least" and got[0]["aggregate"] == "sum"
    assert got[0]["entity_status"] == "inherited" and got[0]["entity_keys"] == SUBJECT
    assert got[0]["status"] == "proposed" and got[0]["model_revision"] == "m-1" and got[0]["recorded_at"]
    assert got[0]["span"]["start"] == PASSAGES[0]["text"].index("8")


def test_no_candidate_no_call_no_table(db):
    chat = Chat()
    out = run(db, chat, passages=[PASSAGES[1]])
    assert out["status"] == "no_candidates" and out["calls"] == 0 and chat.seen == [] and not table_exists(db)


def test_no_offer_no_call(db):
    chat = Chat()
    assert run(db, chat, offer=[])["status"] == "no_offer" and chat.seen == [] and not table_exists(db)


def test_invalid_twice_keeps_the_old_rows(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    out = run(db, Chat("no", "no"))
    assert out["status"] == "failed" and out["calls"] == 2
    assert [r["value"] for r in rows(db)] == ["8"]


# ---- ST-9 -------------------------------------------------------------------------------------------------------------

def test_st9_rerun_keeps_human_decisions_and_replaces_proposed(db):
    run(db, Chat({"terms": [term(passage="P1", value="8"), term(passage="P1", value="10")]}))
    st.ensure(db)
    st.ensure(db)   # the DDL runs twice
    db.sql("UPDATE v2_stated_terms SET status = 'corrected', actor = 'rm' WHERE value = '8';"
           "INSERT INTO v2_stated_terms (dataset, source_id, source_revision, chunk_id, span, about, bound, aggregate, value, status, actor) "
           "VALUES ('manufacturing', 'src:zh04', 'r', 'c1', '{}', 'x', 'equals', 'none', '99', 'rejected', 'rm');")
    out = run(db, Chat({"terms": [term(passage="P1", value="10", bound="at_most")]}))
    got = {(r["value"], r["status"]) for r in rows(db)}
    assert got == {("8", "corrected"), ("99", "rejected"), ("10", "degraded")}
    assert out["kept"] == 1


def test_st9_a_rejected_term_is_not_proposed_again(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    db.sql("UPDATE v2_stated_terms SET status = 'rejected', actor = 'rm';")
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    assert [(r["value"], r["status"]) for r in rows(db)] == [("8", "rejected")]


def test_save_replaces_only_its_own_source(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    run(db, Chat({"terms": [term(passage="P1", value="10")]}), source={"id": "src:other", "title": "T"})
    run(db, Chat({"terms": [term(passage="P1", value="8", bound="equals")]}))
    assert sorted((r["source_id"], r["value"]) for r in rows(db)) == [("src:other", "10"), ("src:zh04", "8")]


# ---- ST-10 ------------------------------------------------------------------------------------------------------------

def test_st10_reader_without_access_gets_nothing(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    run(db, Chat({"terms": [term(passage="P1", value="10", about="Sales_SalesOrderHeader.DueDate")]}), source={"id": "src:other", "title": "T"})
    assert {r["source_id"] for r in st.terms_for(db, "manufacturing", lambda s: True)} == {"src:zh04", "src:other"}
    only = st.terms_for(db, "manufacturing", lambda s: s == "src:other")
    assert [r["value"] for r in only] == ["10"] and all("src:zh04" not in json.dumps(r, ensure_ascii=False) for r in only)
    assert st.terms_for(db, "manufacturing", lambda s: False) == []
    assert [r["value"] for r in st.terms_for(db, "manufacturing", lambda s: True, definitions={QTY})] == ["8"]
    assert st.terms_for(db, "financial-services", lambda s: True) == []


def test_terms_for_without_table_is_empty_and_creates_nothing(db):
    assert st.terms_for(db, "manufacturing", lambda s: True) == [] and not table_exists(db)


# ---- ST-11: backfill ----------------------------------------------------------------------------------------------------

DOCUMENTS = [{"source": SOURCE, "chunks": PASSAGES, "offer": OFFER, "subject_keys": SUBJECT},
             {"source": {"id": "src:plain", "title": "P"}, "chunks": [PASSAGES[1]], "offer": OFFER, "subject_keys": {}},
             {"source": {"id": "src:noo", "title": "N"}, "chunks": [PASSAGES[0]], "offer": [], "subject_keys": {}}]


def test_st11_dry_run_lists_documents_and_calls_nothing(db):
    chat, out = Chat(), []
    plan = st.run_backfill(db, "manufacturing", DOCUMENTS, chat, lambda name: [], record=False, out=out.append)
    assert plan == {"documents": ["src:zh04"], "calls": 1, "recorded": 0, "no_offer": ["src:noo"]}
    assert chat.seen == [] and not table_exists(db) and any("src:zh04" in line for line in out) and any("1 call" in line for line in out)
    assert any("src:noo" in line and "no_offer" in line for line in out)


def test_record_makes_the_calls_and_writes(db):
    chat = Chat({"terms": [term(passage="P1", value="8")]})
    plan = st.run_backfill(db, "manufacturing", DOCUMENTS, chat, lambda name: [], record=True, out=lambda line: None)
    assert plan["recorded"] == 1 and len(chat.seen) == 1 and [r["value"] for r in rows(db)] == ["8"]


def test_record_without_a_key_refuses(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    assert st.main(["backfill", "--state", str(tmp_path / "state"), "--dataset", "manufacturing", "--record"]) == 2
    assert "MISTRAL_API_KEY" in capsys.readouterr().err and not (tmp_path / "state").exists()


def test_a_state_a_server_holds_is_refused(tmp_path, capsys):
    state = tmp_path / "state"
    with review_database(state, pg_bin()):
        pass
    with (state / "review.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        code = st.main(["backfill", "--state", str(state), "--dataset", "manufacturing", "--pg-bin", str(pg_bin())])
    assert code == 1 and "already in use" in capsys.readouterr().err


def test_a_missing_state_is_refused(tmp_path, capsys):
    assert st.main(["backfill", "--state", str(tmp_path / "none"), "--dataset", "manufacturing"]) == 2
    assert not (tmp_path / "none").exists()


# ---- ST-1: the switch ------------------------------------------------------------------------------------------------

def ingest_once(tmp_path, monkeypatch, chat=None):
    dataset, source = "manufacturing", "manufacturing:source:MFG-006"
    principal = principal_for(dataset)
    monkeypatch.setattr(workspace_server.WorkspaceRequest, "principal", lambda _: principal)
    monkeypatch.setattr(workspace_server, "resolve_session", lambda *_: principal)
    labeler = FixtureLabeler(lambda anchors, definitions: {"labels": []})
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence", evidence_labeler=labeler, chunk_embedder=None,
            mapping_embedder=None, interpreter=Interpreter(chat or Scripted(lead_chat))) as call:
        status, result = ingest(call, dataset, source)
        return status, result, table_exists(database)


def test_st1_switch_off_ingest_has_no_terms_and_no_table(tmp_path, monkeypatch):
    monkeypatch.delenv("V2_STATED_TERMS", raising=False)
    status, result, table = ingest_once(tmp_path, monkeypatch)
    assert status == 200 and result["evidenceLinks"]["status"] == "saved" and "statedTerms" not in result and not table


class Both(Scripted):
    """Answers the linker's calls and the stated-terms call."""

    def complete(self, system, user):
        if system == st.SYSTEM:
            first = json.loads(user.splitlines()[-1])[0]["id"]
            return json.dumps({"terms": [term(passage=first, about=LEAD, value="14", bound="at_most", aggregate="none", unit="calendar days")]})
        return super().complete(system, user)


def test_switch_on_ingest_saves_links_and_terms(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_STATED_TERMS", "1")
    monkeypatch.setattr(st, "offer_for", lambda *a, **k: [{"id": LEAD, "label": "lead time"}])
    status, result, table = ingest_once(tmp_path, monkeypatch, Both(lead_chat))
    assert status == 200 and result["evidenceLinks"]["status"] == "saved" and result["evidenceLinks"]["selected"] == 1
    assert result["statedTerms"] == {"status": "saved", "kept": 1, "calls": 1} and table


def test_backfill_dry_run_reads_a_real_state(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("V2_STATED_TERMS", "1")
    ingest_once(tmp_path, monkeypatch)
    assert st.main(["backfill", "--state", str(tmp_path / "state"), "--dataset", "manufacturing", "--pg-bin", str(pg_bin())]) == 0
    assert " call" in capsys.readouterr().out
    with review_database(tmp_path / "state", pg_bin()) as database:
        assert not table_exists(database)


# ---- review fixes ------------------------------------------------------------------------------------------------------

def with_revision(**kw):
    return [{**PASSAGES[0], **kw}, PASSAGES[1]]


def test_i2_a_new_revision_does_not_bring_back_a_rejected_term(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    db.sql("UPDATE v2_stated_terms SET status = 'rejected', actor = 'rm';")
    again = with_revision(chunk_id="c9", source_revision="b" * 64, text=PASSAGES[0]["text"].replace("，", " ，"))   # new chunk id, spacing differs
    run(db, Chat({"terms": [term(passage="P1", value="8")]}), passages=again)
    assert [(r["value"], r["status"]) for r in rows(db)] == [("8", "rejected")]


def test_i2_a_corrected_value_blocks_the_models_original(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    db.sql("UPDATE v2_stated_terms SET status = 'corrected', actor = 'rm', value = '10';")
    assert rows(db)[0]["original_value"] == "8"
    again = with_revision(chunk_id="c9", source_revision="b" * 64)
    run(db, Chat({"terms": [term(passage="P1", value="8"), term(passage="P1", value="10")]}), passages=again)
    assert [(r["value"], r["status"]) for r in rows(db)] == [("10", "corrected")]


def test_i2_another_passage_or_entity_is_not_blocked(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    db.sql("UPDATE v2_stated_terms SET status = 'rejected', actor = 'rm';")
    other = [{**PASSAGES[0], "text": "客户至少采购8台。"}]
    run(db, Chat({"terms": [term(passage="P1", value="8")]}), passages=other)
    assert sorted(r["status"] for r in rows(db)) == ["proposed", "rejected"]


def test_i1_terms_of_a_removed_source_are_not_read(db):
    run(db, Chat({"terms": [term(passage="P1", value="8")]}))
    assert st.terms_for(db, "manufacturing", lambda s: True, sources={"src:zh04"})
    assert st.terms_for(db, "manufacturing", lambda s: True, sources={"src:other"}) == []


def test_i1_removing_an_upload_deletes_its_terms(db, tmp_path):
    with test_uploads.serving(db, tmp_path) as call:
        test_uploads.saved(call)
        run(db, Chat({"terms": [term(passage="P1", value="8")]}), source={"id": test_uploads.S, "title": "T"})
        run(db, Chat({"terms": [term(passage="P1", value="10")]}), source={"id": "manufacturing:source:MFG-003", "title": "T"})
        assert test_uploads.remove(call) == (200, {"sourceId": test_uploads.S, "removed": True})
        assert [r["source_id"] for r in rows(db)] == ["manufacturing:source:MFG-003"]


def test_i1_removing_an_upload_works_when_the_table_does_not_exist(db, tmp_path):
    with test_uploads.serving(db, tmp_path) as call:
        test_uploads.saved(call)
        assert test_uploads.remove(call)[0] == 200 and not table_exists(db)


def link(**kw):
    return {"record_role": None, "status": "proposed", "notes": {}, "entity_keys": [{"key": "Sales_Customer.CustomerID=29683", "how": "stated"}], **kw}


def test_i3_a_rejected_or_keyless_subject_link_gives_no_keys():
    assert st.subject_keys_of([link()]) == SUBJECT
    assert st.subject_keys_of([link(status="rejected")]) == {}
    assert st.subject_keys_of([link(entity_keys=[])]) == {}
    assert st.subject_keys_of([link(record_role="reference")]) == {}
    two = [link(), link(entity_keys=[{"key": "Sales_Customer.CustomerID=1", "how": "stated"}])]
    assert st.subject_keys_of(two) == {}


def entity_keys():
    model = {"datasets": [{"name": "Sales_Customer", "fields": [{"name": "CustomerID", "label": "Customer ID"}]},
                          {"name": "Sales_Store", "fields": [{"name": "BusinessEntityID", "label": "Business entity ID"}, {"name": "Name"}]},
                          {"name": "Person_Person", "fields": [{"name": "BusinessEntityID"}, {"name": "FirstName"}, {"name": "LastName"}, {"name": "PhoneNumber"}]}]}
    data = {"Sales_Customer": [{"CustomerID": "29683"}, {"CustomerID": "AB-12"}],
            "Sales_Store": [{"BusinessEntityID": "5", "Name": "Jade Logistics"}, {"BusinessEntityID": "6", "Name": "Jade Logistics"}, {"BusinessEntityID": "7", "Name": "Acme"}],
            "Person_Person": [{"BusinessEntityID": "9", "FirstName": "Ann", "LastName": "Lee", "PhoneNumber": "555 0100"}]}
    return SimpleNamespace(single_key={"Sales_Customer": "CustomerID", "Sales_Store": "BusinessEntityID", "Person_Person": "BusinessEntityID"},
                           fields={d["name"]: [f["name"] for f in d["fields"]] for d in model["datasets"]}, model=model, rows=lambda t: data[t])


def test_m1_lookup_matches_declared_names_and_lettered_keys_only():
    look = st.lookup_of(entity_keys())
    assert look("acme") == [{"key": "Sales_Store.BusinessEntityID=7"}]
    assert len(look("jadelogistics")) == 2                                  # ambiguous: two matches
    assert look("ab-12") == [{"key": "Sales_Customer.CustomerID=AB-12"}]
    assert look("29683") == [] and look("5") == []                          # a bare number is no name
    assert look("ann") == [] and look("lee") == [] and look("5550100") == []   # FirstName, LastName, PhoneNumber are not indexed


def test_m1_a_numeric_key_needs_its_column_or_label():
    look = st.lookup_of(entity_keys())
    assert look("customerid29683") == look("customerid29683") == [{"key": "Sales_Customer.CustomerID=29683"}]
    assert look("customer id 29683".replace(" ", "")) == [{"key": "Sales_Customer.CustomerID=29683"}]
    assert look("customerid29684") == []


def test_m1_offer_for_reads_the_offer_the_links_already_resolved():
    foundation = SimpleNamespace(offered_fields=lambda entity: ["m.T.a", "m.T.b", "m.T.a", "m.T.missing"] if entity == "Order" else [])
    mapper = SimpleNamespace(cards={"i1": {"kind": "field", "dataset": "m", "name": "T.a", "label": "A"},
                                    "i2": {"kind": "field", "dataset": "m", "name": "T.b", "label": "B"}})
    links = [{"notes": {}}, {"notes": {"foundation": {"entity": "Order", "why": "x"}}}]
    assert st.offer_for(foundation, mapper, links) == [{"id": "i1", "label": "A"}, {"id": "i2", "label": "B"}]
    assert st.offer_for(foundation, mapper, [{"notes": {}}]) == [] and st.offer_for(None, mapper, links) == []


def test_m2_span_is_the_validated_position_not_the_first_occurrence():
    ps = [{"chunk_id": "c1", "source_revision": "a" * 64, "text": "Item 28 shipped. Minimum 8 units."}]
    out = []

    class Keep:
        def sql(self, script, **kw):
            out.append(script)
            return "[]"
    st.run_document(Keep(), Chat({"terms": [term(passage="P1", value="8")]}), "d", SOURCE, ps, OFFER, {}, lambda n: [])
    at = ps[0]["text"].index("Minimum 8") + 8
    assert f'"start": {at}' in "".join(out) and f'"end": {at + 1}' in "".join(out)


def test_m3_for_source_never_raises_and_reports_only_the_failed_status(monkeypatch):
    monkeypatch.setattr(st, "offer_for", lambda *a: (_ for _ in ()).throw(TypeError("secret passage text")))
    chat = SimpleNamespace(chat=Chat())
    out = st.for_source(None, chat, {"id": "manufacturing"}, {"id": "s", "title": "t"}, [], [], None, None)
    assert out == {"status": "failed"}


def test_m6_ensure_retries_once_on_a_concurrent_create():
    class Racy:
        calls = 0

        def sql(self, script, **kw):
            self.calls += 1
            if self.calls == 1:
                raise PilotDatabaseError('psql failed: ERROR:  duplicate key value violates unique constraint "pg_type_typname_nsp_index"')
    racy = Racy()
    st.ensure(racy)
    assert racy.calls == 2

    class Broken:
        def sql(self, script, **kw):
            raise PilotDatabaseError("psql failed: syntax error")
    with pytest.raises(PilotDatabaseError):
        st.ensure(Broken())


def test_subject_keys_skip_derived_keys():
    """A derived key (worked out, not stated for the document's own record) never becomes a term's inherited scope."""
    links = [{"status": "proposed", "record_role": None, "entity_keys": [
        {"key": "Sales_Customer.CustomerID=29683", "how": "inherited"},
        {"key": "Sales_SalesOrderHeader.SalesOrderID=1", "how": "derived"}]}]
    assert st.subject_keys_of(links) == {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"}}


def test_condition_is_stored_and_read_back(db):
    t = {**term(value="8", condition="采购8件"), "passage": "P1"}
    run(db, Chat({"terms": [t]}))
    assert [r["condition"] for r in rows(db)] == ["采购8件"]


def test_run_document_sends_context_in_stored_order():
    """Chunks handed over out of order are sent in their stored `order`, so each minimum line gets its own product line."""
    seen = []

    class Spy:
        available = True

        def complete(self, system, user):
            seen.append(user)
            return json.dumps({"terms": []})
    chunks = [{"chunk_id": "c4", "source_revision": "r", "order": 4, "text": "2024年度最低采购量: 10"},
              {"chunk_id": "c1", "source_revision": "r", "order": 1, "text": "第1行: Mountain-200 Black, 38 | BK-M68B-38"},
              {"chunk_id": "c3", "source_revision": "r", "order": 3, "text": "第2行: Women's Mountain Shorts, S | SH-W890-S"},
              {"chunk_id": "c2", "source_revision": "r", "order": 2, "text": "2024年度最低采购量: 8"}]
    with pytest.raises(AttributeError):     # no store here: only the prompt the model receives is checked
        st.run_document(None, Spy(), "manufacturing", {"id": "s", "title": "MFG-ZH-04"}, chunks,
                        [{"id": "Sales_SalesOrderDetail.OrderQty", "label": "OrderQty"}], {}, lambda t: [])
    sent = seen[0]
    assert '"text": "2024年度最低采购量: 8", "context": {"before": "第1行: Mountain-200 Black' in sent
    assert '"text": "2024年度最低采购量: 10", "context": {"before": "第2行: Women\'s Mountain Shorts' in sent


# ---------------------------------------------------------------- review fixes: lookup_of by linked key columns

def _accounts(rows):
    return SimpleNamespace(single_key={}, fields={"Accounts": ["AccountNumber", "Alias", "CustomerID"]}, model={"datasets": []}, rows=lambda t: rows)


def _link(key, status="proposed"):
    return {"status": status, "entity_keys": [{"key": key, "how": "stated"}]}


ACCOUNTS = [{"AccountNumber": "A-1", "Alias": "A-1", "CustomerID": "C-1"}, {"AccountNumber": "A-2", "Alias": "B-2", "CustomerID": "C-1"}]


def test_lookup_of_skips_rejected_links_and_columns_whose_values_repeat():
    keys = _accounts(ACCOUNTS)
    assert st.lookup_of(keys, [_link("Accounts.AccountNumber=A-1", "rejected")])("a-1") == []
    look = st.lookup_of(keys, [_link("Accounts.AccountNumber=A-1"), _link("Accounts.CustomerID=C-1")])
    assert look("a-1") == [{"key": "Accounts.AccountNumber=A-1"}] and look("c-1") == []      # CustomerID repeats: not a key of the table


def test_lookup_of_orders_columns_the_same_way_whatever_the_order_of_the_links():
    keys = _accounts(ACCOUNTS)
    one = st.lookup_of(keys, [_link("Accounts.Alias=A-1"), _link("Accounts.AccountNumber=A-1")])("a-1")
    two = st.lookup_of(keys, [_link("Accounts.AccountNumber=A-1"), _link("Accounts.Alias=A-1")])("a-1")
    assert one == two == [{"key": "Accounts.AccountNumber=A-1"}, {"key": "Accounts.Alias=A-1"}]


def test_for_source_passes_the_key_columns_of_the_datasets_non_rejected_links(monkeypatch):
    from semantic_pipeline_v2 import foundation as fd
    from semantic_pipeline_v2.evidence_links import EvidenceLinks
    seen = {}
    monkeypatch.setattr(EvidenceLinks, "__init__", lambda self, database: None)
    monkeypatch.setattr(EvidenceLinks, "read", lambda self, dataset, source_id=None: [_link("Accounts.AccountNumber=A-1"), _link("Accounts.Alias=A-1", "rejected")])
    monkeypatch.setattr(fd, "load", lambda dataset: None)
    monkeypatch.setattr(st, "offer_for", lambda *a: [])
    monkeypatch.setattr(st, "lookup_of", lambda keys, links=(): seen.setdefault("links", list(links)))
    monkeypatch.setattr(st, "run_document", lambda *a: {"status": "saved", "kept": 0, "calls": 0})
    chat = SimpleNamespace(available=True)
    out = st.for_source(object(), SimpleNamespace(chat=chat), {"id": "d"}, {"id": "s", "title": "t"}, [], [_link("Other.Col=1")], None, None)
    assert out["status"] == "saved" and [k["entity_keys"][0]["key"] for k in seen["links"]] == ["Accounts.AccountNumber=A-1"]


def _snapshot_keys(marked):
    """Two dates of the same two accounts; the date column is marked `snapshot_date` as the model marks it (or not)."""
    extension = [{"vendor_name": "HELIOS", "data": '{"concept": "snapshot_date"}'}]
    model = {"datasets": [{"name": "Accounts", "fields": [{"name": "AsOf", **({"custom_extensions": extension} if marked else {})},
                                                           {"name": "AccountNumber"}, {"name": "CustomerID"}]}]}
    return SimpleNamespace(single_key={}, fields={"Accounts": ["AsOf", "AccountNumber", "CustomerID"]}, model=model,
                           rows=lambda t: [{"AsOf": d, "AccountNumber": a, "CustomerID": c} for d in ("1", "2") for a, c in (("A-1", "C-1"), ("A-2", "C-1"))])


def test_lookup_of_reads_a_snapshot_table_one_date_at_a_time_and_finds_it_by_the_snapshot_date_concept():
    links = [_link("Accounts.AccountNumber=A-1"), _link("Accounts.CustomerID=C-1")]
    look = st.lookup_of(_snapshot_keys(True), links)
    assert look("a-1") == [{"key": "Accounts.AccountNumber=A-1"}] and look("c-1") == []      # A-1 repeats only across dates; C-1 repeats within one
    assert st.lookup_of(_snapshot_keys(False), links)("a-1") == []      # no snapshot_date marker: a repeated value is no key (no column is read as a date by its name)


def _defs(n_extra=0):
    num = {"datatype": "integer"}
    field = lambda t, c, kind=num: {"kind": "field", "source_id": f"m/field/{t}/{c}", "label": c, "source_metadata": kind}   # noqa: E731
    return ([field("Production_Product", "ProductID"), field("Sales_SalesOrderHeader", "SubTotal"),
             field("Sales_SalesOrderDetail", "OrderQty"), field("Other_Table", "Hidden"),
             {"kind": "relationship", "source_metadata": {"from": "Sales_SalesOrderHeader", "to": "Sales_SalesOrderDetail"}}]
            + [field("Sales_SalesOrderDetail", f"Col{n}") for n in range(n_extra)])


def test_s2b_offer_without_a_foundation_note_is_the_measure_list():
    links = [{"definition_id": "Production_Product.ProductID", "status": "proposed", "notes": {}},
             {"definition_id": "Sales_SalesOrderHeader.SubTotal", "status": "proposed", "notes": {}},
             {"definition_id": "Other_Table.Hidden", "status": "rejected", "notes": {}}]
    offer = st.offer_for(None, None, links, defs=_defs())
    ids = [o["id"] for o in offer]
    assert "Sales_SalesOrderDetail.OrderQty" in ids and "Production_Product.ProductID" in ids      # one relationship hop
    assert "Other_Table.Hidden" not in ids                                                         # the rejected link's table
    assert all({"id", "label"} <= set(o) <= {"id", "label", "description"} for o in offer)
    assert len(st.offer_for(None, None, links, defs=_defs(120))) == 80
    assert st.offer_for(None, None, links) == []                                                   # no defs given: as before


def test_s2b_foundation_offer_stays_first():
    foundation = SimpleNamespace(offered_fields=lambda entity: ["m.T.a"])
    mapper = SimpleNamespace(cards={"i1": {"kind": "field", "dataset": "m", "name": "T.a", "label": "A"}})
    links = [{"notes": {"foundation": {"entity": "Order"}}, "definition_id": "Production_Product.ProductID"}]
    assert st.offer_for(foundation, mapper, links, defs=_defs()) == [{"id": "i1", "label": "A"}]


def test_a_failed_provider_call_does_not_stop_the_backfill(db):
    """One cut or failed reply marks that document failed and the next document is still read."""
    from semantic_pipeline_v2.interpreter import ChatError

    class Flaky(Chat):
        def complete(self, system, user, **kw):
            self.seen.append(user)
            if len(self.seen) == 1:
                raise ChatError("The provider did not return a usable reply (ValueError).")
            return json.dumps({"terms": [term(passage="P1", value="8")]})
    second = {"source": {"id": "src:zh04b", "title": "B"}, "chunks": PASSAGES, "offer": OFFER, "subject_keys": SUBJECT}
    out = []
    plan = st.run_backfill(db, "manufacturing", [DOCUMENTS[0], second], Flaky(), lambda name: [], record=True, out=out.append)
    assert plan["recorded"] == 1 and any("src:zh04: failed" in line for line in out)


def test_the_reader_gets_the_larger_reply_budget():
    """A contract may state many terms: the reader asks the client for its larger reply budget (with_model), when it has one."""
    class Big:
        model, available = "m", True

        def with_model(self, model):
            self.widened = model
            return self
    chat = Big()
    assert st._reader(chat) is chat and chat.widened == "m"
    plain = Chat()
    assert st._reader(plain) is plain


def test_s1c_offer_items_carry_a_short_description():
    defs = _defs()
    defs[0]["source_metadata"] = {"datatype": "integer", "description": "d" * 200}
    defs[2]["source_metadata"] = {"datatype": "integer", "comment": "Quantity ordered"}
    links = [{"definition_id": "Production_Product.ProductID", "status": "proposed", "notes": {}},
             {"definition_id": "Sales_SalesOrderHeader.SubTotal", "status": "proposed", "notes": {}}]
    by_id = {o["id"]: o for o in st.offer_for(None, None, links, defs=defs)}
    assert by_id["Production_Product.ProductID"]["description"] == "d" * 120
    assert by_id["Sales_SalesOrderDetail.OrderQty"]["description"] == "Quantity ordered"
    assert "description" not in by_id["Sales_SalesOrderHeader.SubTotal"]
