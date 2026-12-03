"""Fix round 2 of the lookup tool (docs/plans/2026-12-01-v2-ask-ontology-lookup.md, second review of 1 December).
Fake session and fake database, as test_ask_lookup; no model call, no server."""
from copy import deepcopy
import json
from pathlib import Path
import re

import pytest

from semantic_pipeline_v2 import ask_agent, foundation as fd
from semantic_pipeline_v2._pilot_postgres import PilotDatabaseError
from semantic_pipeline_v2.ask_agent import loop, tools
from semantic_pipeline_v2.ask_agent.loop import Answer
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.metric_sql import _record_checked, record_sql
from semantic_pipeline_v2.workspace import load_workspace
import semantic_pipeline_v2.answer_path as ap
from test_ask_lookup import ADMIN, DEFS, FIN, MFG, ORDER, ROW, WANTED, FakeDB, _defs, session  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
TABLES = {d["source_metadata"]["name"] for defs in DEFS.values() for d in defs if d["kind"] == "dataset"}


def restricted(dataset, hidden):
    """The dataset's workspace as an account sees it whose workbook part holding table `hidden` is withheld."""
    ws = deepcopy(load_workspace(dataset))
    keep = [d["source_metadata"]["name"] for d in DEFS[dataset] if d["kind"] == "dataset" and d["source_metadata"]["name"] != hidden]
    for s in ws["sources"]:
        if s.get("kind") == "workbook":
            s["structuredImport"] = {**(s.get("structuredImport") or {}), "tables": [{"name": t} for t in keep]}
    if not any(s.get("kind") == "workbook" for s in ws["sources"]):
        ws["sources"].append({"id": "open", "kind": "workbook", "title": "open part", "structuredImport": {"tables": [{"name": t} for t in keep]}})
    ws["sources"].append({"id": "closed", "kind": "workbook", "title": "closed part", "access": "withheld"})
    return ws, {"id": "r", "role": "viewer", "datasets": [dataset], "withheld": ["closed"]}


def names_shown(s):
    """Table names and Table.Column references in what the session logged: the trace (agent.steps) and every message."""
    text = json.dumps([s.trace, s.outputs], ensure_ascii=False, default=str)
    return sorted({t for t in TABLES if re.search(rf"(?<![A-Za-z_]){re.escape(t)}(?![A-Za-z_])", text)}
                  | set(re.findall(r"\b[A-Z][A-Za-z]*_[A-Za-z_]+\.[A-Za-z]+\b", text)))


# ---------------------------------------------------------------- I-1: a restricted account never sees a table name

@pytest.mark.parametrize("dataset, hidden, question, entity, keys, path, code", [
    (MFG, "Purchasing_Vendor", "Which category is product 707 in?", "Product", ["707"], "in_category", "other_table"),
    (MFG, "Purchasing_Vendor", "Which product is on step 3 of work order 13 for product 747?", "WorkOrderStep",
     ["13", "747", "3"], "product.name", "no_join"),
    (FIN, "Loan_Txn", "Which branch is customer C00042's home branch?", "Customer", ["C00042"], "home_branch.name", "target_no_table"),
    (FIN, "Loan_Txn", "What does report r7 line 2 report?", "ReportedTransaction", ["r7", "2"], "report.nr", "cycle"),
])
def test_i1_a_refused_path_names_no_table_for_a_restricted_account(dataset, hidden, question, entity, keys, path, code):
    ws, who = restricted(dataset, hidden)
    s = session(question, FakeDB([]), dataset=dataset, ws=ws, who=who)
    got = s.lookup_paths(entity)
    refused = {r["path"]: r for r in got["refused"]}
    head = next(p for p in refused if path == p or path.startswith(p + "."))
    assert refused[head]["code"] == code and refused[head]["reason"], refused[head]
    out = s.lookup(entity, keys, [path])
    assert out["error"] == tools.LOOKUP_REFUSED[code], out
    assert not names_shown(s), names_shown(s)


def test_i1_the_route_and_failure_replies_name_no_table_for_a_restricted_account():
    ws, who = restricted(FIN, "Loan_Txn")
    q = "Which segment has the customer of transaction T9, and of the account's holder, on 5 November 2026?"
    s = session(q, FakeDB([]), dataset=FIN, ws=ws, who=who)
    out = s.lookup("CasaTransaction", ["T9"], ["by_customer.segment", "on_account.held_by.segment"], date="5 November 2026")
    assert out["error"] == tools.LOOKUP_ROUTE, out

    class Broken(FakeDB):
        def sql(self, text, **params):
            if "json_agg(t)" in text:
                raise PilotDatabaseError(f"relation v2_facts_x.casa_txn failed: {text}")
            return super().sql(text, **params)
    s2 = session(q, Broken(), dataset=FIN, ws=ws, who=who)
    out = s2.lookup("CasaTransaction", ["T9"], ["by_customer.segment"], date="5 November 2026")
    assert out["error"] == tools.LOOKUP_FAILED, out
    assert not names_shown(s) and not names_shown(s2), (names_shown(s), names_shown(s2))


# ---------------------------------------------------------------- I-2: a joined table not joined on the batch is filtered


def _hand(monkeypatch):
    """A hand-made layer: T_Order (batch column) points to T_Party (batch column, joined on PartyID only)."""
    defs = [{"kind": "dataset", "source_id": "x/dataset/T_Order", "source_metadata": {"name": "T_Order", "primary_key": ["SourceBatch", "OrderID"]}},
            {"kind": "dataset", "source_id": "x/dataset/T_Party", "source_metadata": {"name": "T_Party", "primary_key": ["PartyID"]}},
            {"kind": "relationship", "source_id": "x/relationship/r", "source_metadata": {
                "from": "T_Order", "to": "T_Party", "from_columns": ["PartyID"], "to_columns": ["PartyID"]}}]
    for t, cols in (("T_Order", ("SourceBatch", "OrderID", "PartyID")), ("T_Party", ("SourceBatch", "PartyID", "Name"))):
        defs += [{"kind": "field", "id": f"x:field/{t}/{c}", "source_id": f"x/field/{t}/{c}", "label": c,
                  "expression": [{"dialect": "ANSI_SQL", "expression": c}], "source_metadata": {}} for c in cols]
    onto = {"ontology": [
        {"concept": "Order", "type": "EntityType", "identify_by": ["nr"], "relationships": [
            {"name": "nr", "roles": [{"concept": "Nr"}], "multiplicity": "OneToOne"},
            {"name": "by_party", "roles": [{"concept": "Party"}], "multiplicity": "ManyToOne"}]},
        {"concept": "Party", "type": "EntityType", "identify_by": ["nr"], "relationships": [
            {"name": "nr", "roles": [{"concept": "Nr"}], "multiplicity": "OneToOne"},
            {"name": "name", "roles": [{"concept": "String"}], "multiplicity": "ManyToOne"}]}]}
    mapping = {"concept_mappings": [
        {"concept": "Order", "object_mappings": [{"referent_mappings": [{"relationship": "nr", "expression": "T_Order.OrderID"}]}],
         "link_mappings": [{"children": [{"relationship": "by_party", "object_mapping": {"concept": "Party", "referent_mappings": [
             {"relationship": "nr", "expression": "T_Order.PartyID"}]}}]}]},
        {"concept": "Party", "object_mappings": [{"referent_mappings": [{"relationship": "nr", "expression": "T_Party.PartyID"}]}],
         "link_mappings": [{"children": [{"relationship": "name", "object_mapping": {"concept": "String", "expression": "T_Party.Name"}}]}]}]}
    monkeypatch.setattr(ap, "_list_metric_defs", lambda db, dataset: defs)
    ws = deepcopy(load_workspace(MFG))
    ws["sources"].append({"id": "w", "kind": "workbook", "title": "w", "citation": {"sha256": "batch-7"},
                          "structuredImport": {"tables": [{"name": "T_Order"}, {"name": "T_Party"}]}})
    return Session("Who is the party of order 7?", ws, ADMIN, database=FakeDB([{"a1": "Synthetic Party"}]),
                   foundation=fd.Foundation(onto, mapping))


def test_i2_a_joined_table_with_a_batch_column_not_joined_on_it_gets_the_workspace_batch(monkeypatch):
    s = _hand(monkeypatch)
    out = s.lookup("Order", ["7"], ["by_party.name"])
    assert "error" not in out, out
    sql = " ".join(s.ctx.db.records()[0].split())
    assert "t_order.sourcebatch = 'batch-7'" in sql and "t_party.sourcebatch = 'batch-7'" in sql, sql


# ---------------------------------------------------------------- snapshot tables: by declaration (controller, 1 December)

LATEST = "2026-11-05"


class Dated(FakeDB):
    """A fake database whose snapshot tables hold dates up to LATEST."""

    def __init__(self, rows=()):
        super().__init__(rows, latest=LATEST)


def test_a_snapshot_record_without_a_stated_date_reads_the_latest_date_and_says_so_under_assumed():
    db = Dated([{"a1": "Retail"}])
    s = session("Which segment is customer C00042 in?", db, dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"])
    assert "error" not in out and "needs" not in out, out
    sql = " ".join(db.records()[0].split())
    assert f"customers.businessdate = '{LATEST}'" in sql, sql
    fact = s.facts[out["facts"][0]["id"]]
    assert fact["assumed"] == {"BusinessDate": LATEST} and fact["assumedNote"] == ap.NOTE_LATEST.format(day=ap._spoken(LATEST))


def test_a_snapshot_record_with_a_stated_date_uses_that_date_and_assumes_nothing():
    db = Dated([{"a1": "Retail"}])
    s = session("Which segment was customer C00042 in on 4 November 2026?", db, dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"], date="4 November 2026")
    assert "error" not in out, out
    assert "customers.businessdate = '2026-11-04'" in " ".join(db.records()[0].split())
    assert "assumed" not in s.facts[out["facts"][0]["id"]]
    unstated = s.lookup("Customer", ["C00042"], ["segment"], date="6 November 2026")
    assert unstated["error"] == tools.LOOKUP_DATE.format(value=repr("6 November 2026"))


def test_a_record_of_a_table_with_no_snapshot_date_gets_no_date_handling():
    db = Dated([ROW])
    s = session(ORDER, db)
    out = s.lookup("PurchaseOrder", ["4004"], WANTED)
    assert "error" not in out, out
    assert "businessdate" not in db.records()[0].lower() and not any("assumed" in s.facts[f["id"]] for f in out["facts"])
    assert not [q for q in db.seen if "json_build_array(MIN" in q]          # no date range was read


def test_a_declared_snapshot_table_whose_rows_do_not_repeat_is_read_as_an_event_table_with_no_date():
    # K2 fix round 3 (N-1, controller 3 December): the declaration cannot tell an event table from a state table, so
    # whether the records repeat across dates is read from the data (`rows_repeat`), as the sum, count and metric reads do
    db = Dated([{"a1": "Retail"}])
    db.repeats = False
    s = session("Which segment is customer C00042 in?", db, dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"])
    assert "businessdate" not in db.records()[0].lower() and "assumed" not in s.facts[out["facts"][0]["id"]]
    assert [q for q in db.seen if "COUNT(*) - COUNT(DISTINCT" in q]          # rows_repeat is asked


def test_the_snapshot_rule_names_no_dataset_table_or_field():
    import inspect
    body = inspect.getsource(Session._snapshot_day)
    assert not [n for n in ("BusinessDate", "SourceBatch", "Customers", "finance", "manufacturing", "CustomerID") if n in body]
    assert not [n for n in TABLES if n in body]


# ---------------------------------------------------------------- the evaluator sees what ran


class Judge:
    def __init__(self):
        self.prompts = []

    def run_sync(self, prompt, **_):
        self.prompts.append(json.loads(prompt))
        return type("R", (), {"output": loop.Verdict(conditions=[], answers_the_question=True, chose_for_user=[], gap="")})()


def _judged(s):
    judge, s.conclusion = Judge(), None
    loop._evaluate(s, judge, "q", [], Answer(value_from="F1", sentence="x"), loop.RunUsage(), 5)
    return judge.prompts[0]["plans_run"]


def test_the_evaluator_input_for_a_query_only_trace_is_as_before():
    s = session(ORDER, FakeDB())
    s.understood = {"conditions": []}
    s.trace = [{"tool": "find_concepts", "args": {"words": "x"}, "result": "{}"},
               {"tool": "query", "args": {"plan": {"measure": "m"}}, "result": '{"value": 3}'},
               {"tool": "query", "args": {"plan": {"measure": "n"}}, "result": '{"error": "e"}'}]
    before = [{"plan": t["args"].get("plan"), "result": t["result"]} for t in s.trace if t["tool"] == "query"]   # HEAD's line
    assert json.dumps(_judged(s)) == json.dumps(before)


def test_the_evaluator_sees_a_lookup_among_the_plans_run():
    s = session(ORDER, FakeDB([ROW]))
    s.understood = {"conditions": []}
    s.call("lookup", entity="PurchaseOrder", key_values=["4004"], attributes=WANTED)
    plans = _judged(s)
    assert plans and plans[0]["lookup"]["entity"] == "PurchaseOrder" and "Synthetic Vendor One" in plans[0]["result"]


# ---------------------------------------------------------------- the stop and stall rules after a lookup

def test_a_lookup_that_covers_every_condition_says_answer_next_like_query():
    s = session(ORDER, FakeDB([ROW]))
    s.understood = {"conditions": [{"text": "purchase order 4004", "english": "purchase order 4004"}]}
    out = s.lookup("PurchaseOrder", ["4004"], WANTED)
    assert out["covers"] == ["purchase order 4004"] and out["open_conditions"] == [], out
    assert s.covered_by == out["facts"][0]["id"] and out["next"] == tools.ANSWER_NOW.format(fid=s.covered_by)


def test_lookup_paths_found_count_as_new_for_the_stall_rule():
    found = tools._candidates("find_concepts", {"concepts": [], "lookups": [{"entity": "PurchaseOrder", "paths": ["ship_date"]}]})
    assert found
    assert tools._candidates("find_concepts", {"concepts": []}) == set()


# ---------------------------------------------------------------- replies the first round did not test

def test_the_key_count_the_empty_attributes_an_unknown_entity_and_an_entity_without_a_table():
    s = session(ORDER, FakeDB([ROW]))
    assert s.lookup("PurchaseOrder", ["4004", "1"], WANTED)["error"] == tools.LOOKUP_KEY.format(entity="PurchaseOrder", parts="nr")
    assert s.lookup("PurchaseOrder", ["4004"], [])["error"] == tools.LOOKUP_NO_PATH
    assert s.lookup("Spaceship", ["4004"], WANTED)["error"] == tools.LOOKUP_ENTITY.format(entity="Spaceship")
    assert s.lookup("Contract", ["4004"], ["contract_number"])["error"] == tools.LOOKUP_REFUSED["no_table"]


def test_the_route_refusal_inside_lookup():
    q = "Which segment has the customer of transaction T9, and of the account's holder, on 5 November 2026?"
    s = session(q, FakeDB([]), dataset=FIN)
    out = s.lookup("CasaTransaction", ["T9"], ["by_customer.segment", "on_account.held_by.segment"], date="5 November 2026")
    assert out["error"] == tools.LOOKUP_ROUTE and "more than one declared path" in s.trace[-1]["detail"]


# ---------------------------------------------------------------- the final statement check

def test_the_final_check_refuses_a_subquery_a_second_statement_distinct_and_an_extra_projection():
    defs = DEFS[MFG]
    found = fd.load(MFG, environ={fd.SWITCH: "1"})
    from semantic_pipeline_v2 import ontology_paths as op
    attrs = op.paths(found, defs, "PurchaseOrder")["attributes"]
    got = record_sql(MFG, "Purchasing_PurchaseOrderHeader", {"PurchaseOrderID": "4004"}, [attrs[p] for p in WANTED], defs)
    sql, tables = got["sql"], got["tables"]
    bad = [sql.replace("FROM v2_facts_manufacturing.purchasing_purchaseorderheader",
                       "FROM (SELECT * FROM v2_facts_manufacturing.purchasing_purchaseorderheader) AS purchasing_purchaseorderheader"),
           sql + "; SELECT 1",
           sql.replace("SELECT ", "SELECT DISTINCT ", 1),
           sql.replace(" AS a3", " AS a3, purchasing_vendor.name AS a4")]
    for b in bad:
        assert b != sql
        with pytest.raises(ValueError):
            _record_checked(b, 3, tables, defs)


# ---------------------------------------------------------------- wording, cache, live log

def test_the_withheld_data_sentence_fits_a_measure_and_a_record_and_has_a_chinese_entry():
    from test_i18n_server_text import dictionary, shape
    assert "measure" not in tools.WITHHELD_DATA and "withheld" in tools.WITHHELD_DATA
    assert shape(tools.WITHHELD_DATA) in {shape(k) for k in dictionary()}


def test_the_given_foundation_is_read_once_per_file_state(monkeypatch, tmp_path):
    monkeypatch.setenv("V2_ASK_ONTOLOGY", "1")
    reads = []
    real = fd.load
    monkeypatch.setattr(fd, "load", lambda *a, **k: reads.append(a) or real(*a, **k))
    ask_agent._given.cache_clear()
    a, b = ask_agent.foundation_of(MFG, None), ask_agent.foundation_of(MFG, None)
    assert a is b and len(reads) == 1
    onto, mapping = fd.files(MFG)
    for p in (onto, mapping):
        (tmp_path / p.name).write_bytes(p.read_bytes())
    monkeypatch.setattr(fd, "files", lambda dataset, folder=None: (tmp_path / onto.name, tmp_path / mapping.name))
    ask_agent.foundation_of(MFG, None)
    assert len(reads) == 2                        # another file state is read again


def test_the_live_log_shows_the_entity_and_never_a_key_or_a_withheld_entity():
    s = session(ORDER, FakeDB([ROW]))
    assert s._shown("lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": WANTED}) == ("PurchaseOrder", None)
    ws, who = restricted(MFG, "Purchasing_Vendor")
    r = session(ORDER, FakeDB([ROW]), ws=ws, who=who)
    assert r._shown("lookup", {"entity": "Vendor", "key_values": ["1636"], "attributes": ["name"]}) == (None, None)
    assert r._shown("lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": WANTED}) == ("PurchaseOrder", None)


def test_the_page_has_a_lookup_line_with_its_chinese_entries():
    page = (ROOT / "docs/design/v2-workspace/app/src/AskProgress.jsx").read_text(encoding="utf-8")
    line = re.search(r"\n  lookup: \[([^\]]*)\]", page)
    assert line, "no lookup line in LOG"
    texts = re.findall(r"'([^']*)'", line.group(1))
    zh = (ROOT / "docs/design/v2-workspace/i18n/zh-CN.pipeline.js").read_text(encoding="utf-8")
    for text in texts[:4]:
        assert json.dumps(text.replace("{", "｛").replace("}", "｝"), ensure_ascii=False) in zh, text
    noun = texts[4]
    assert f'"｛count｝ {noun}s"' in zh and f'"｛count｝ {noun}"' in zh
    built = (ROOT / "docs/design/v2-workspace/pipeline.js").read_text(encoding="utf-8")
    assert texts[0] in built                       # the built page carries the line


def test_an_answer_from_a_lookup_that_read_the_latest_date_says_so_under_assumed(monkeypatch):
    from pydantic_ai.models.function import FunctionModel
    from test_ask_agent_loop import OK, Script, understood
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    s = session("Which segment is customer C00042 in?", Dated([{"a1": "Retail"}]), dataset=FIN)
    script = Script(understood(concepts=["customer segment"]),
                    ("tool", "lookup", {"entity": "Customer", "key_values": ["C00042"], "attributes": ["segment"]}),
                    ("answer", {"value_from": "F1", "facts": ["F1"], "citations": [], "assumed": [], "sentence": "Retail."}), OK)
    out = loop.run(s, "Which segment is customer C00042 in?", [], model=FunctionModel(script))
    assert out["kind"] == "answer", out
    assert out["assumed"] == [ap.NOTE_LATEST.format(day=ap._spoken(LATEST))]
    assert out["facts"][0]["assumed"] == {"BusinessDate": LATEST} and "assumedNote" not in out["facts"][0]


# ---------------------------------------------------------------- fix round 3

def _snap_layer(monkeypatch, primary, concept):
    """A hand-made table T_Day with a time field Day (concept `concept`) and primary key `primary`."""
    defs = [{"kind": "dataset", "source_id": "x/dataset/T_Day", "source_metadata": {"name": "T_Day", "primary_key": primary}}]
    for c, time, cid in (("Id", False, None), ("Day", True, concept), ("Name", False, None)):
        defs.append({"kind": "field", "id": f"x:field/T_Day/{c}", "source_id": f"x/field/T_Day/{c}", "label": c, "concept_id": cid,
                     "expression": [{"dialect": "ANSI_SQL", "expression": c}],
                     "source_metadata": {"dimension": {"is_time": time}}})
    onto = {"ontology": [{"concept": "Thing", "type": "EntityType", "identify_by": ["nr"], "relationships": [
        {"name": "nr", "roles": [{"concept": "Nr"}], "multiplicity": "OneToOne"},
        {"name": "name", "roles": [{"concept": "String"}], "multiplicity": "ManyToOne"}]}]}
    mapping = {"concept_mappings": [{"concept": "Thing", "object_mappings": [{"referent_mappings": [
        {"relationship": "nr", "expression": "T_Day.Id"}]}], "link_mappings": [{"children": [
            {"relationship": "name", "object_mapping": {"concept": "String", "expression": "T_Day.Name"}}]}]}]}
    monkeypatch.setattr(ap, "_list_metric_defs", lambda db, dataset: defs)
    db = Dated([{"a1": "Synthetic thing"}])
    return Session("What is thing 7 called?", load_workspace(MFG), ADMIN, database=db, foundation=fd.Foundation(onto, mapping)), db


def test_r3_i1_a_snapshot_date_field_outside_the_primary_key_gets_no_date_handling(monkeypatch):
    s, db = _snap_layer(monkeypatch, ["Id"], "snapshot_date")
    out = s.lookup("Thing", ["7"], ["name"])
    assert "error" not in out and "t_day.day" not in db.records()[0].lower(), (out, db.seen)
    assert not [q for q in db.seen if "MIN(" in q or "MAX(" in q] and "assumed" not in s.facts[out["facts"][0]["id"]]


def test_r3_i1_a_date_column_in_the_primary_key_without_the_snapshot_concept_gets_no_date_handling(monkeypatch):
    s, db = _snap_layer(monkeypatch, ["Day", "Id"], "order_date")
    out = s.lookup("Thing", ["7"], ["name"])
    assert "error" not in out and "t_day.day" not in db.records()[0].lower(), (out, db.seen)
    assert not [q for q in db.seen if "MIN(" in q or "MAX(" in q] and "assumed" not in s.facts[out["facts"][0]["id"]]


def test_r3_the_latest_date_is_taken_within_the_workspace_batch():
    db = Dated([{"a1": "Retail"}])
    db.batch_latest = "2026-11-04"          # a later date (LATEST) exists only in another batch
    s = session("Which segment is customer C00042 in?", db, dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"])
    assert "error" not in out, out
    assert "customers.businessdate = '2026-11-04'" in " ".join(db.records()[0].split())
    assert s.facts[out["facts"][0]["id"]]["assumed"] == {"BusinessDate": "2026-11-04"}


def test_r3_a_record_absent_on_the_latest_date_is_said_with_that_date():
    s = session("Which segment is customer C00042 in?", Dated([]), dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"])
    assert out["error"] == tools.LOOKUP_NONE_LATEST.format(entity="Customer", day=LATEST), out


def test_r3_a_record_absent_on_a_stated_date_is_said_with_that_date():
    s = session("Which segment was customer C00042 in on 4 November 2026?", Dated([]), dataset=FIN)
    out = s.lookup("Customer", ["C00042"], ["segment"], date="4 November 2026")
    assert out["error"] == tools.LOOKUP_NONE_ON.format(entity="Customer", day="2026-11-04"), out


def test_r3_the_absent_record_sentences_have_chinese_entries():
    from test_i18n_server_text import dictionary, shape
    keys = {shape(k) for k in dictionary()}
    assert shape(tools.LOOKUP_NONE_LATEST) in keys and shape(tools.LOOKUP_NONE_ON) in keys


def test_r3_a_changed_foundation_file_is_read_again_with_its_new_content(monkeypatch, tmp_path):
    import os
    monkeypatch.setenv("V2_ASK_ONTOLOGY", "1")
    onto, mapping = fd.files(MFG)
    for p in (onto, mapping):
        (tmp_path / p.name).write_bytes(p.read_bytes())
    monkeypatch.setattr(fd, "files", lambda dataset, folder=None: (tmp_path / onto.name, tmp_path / mapping.name))
    ask_agent._given.cache_clear()
    assert "SyntheticGadget" not in ask_agent.foundation_of(MFG, None).entities
    path = tmp_path / onto.name
    before = path.stat().st_mtime_ns
    path.write_text(path.read_text(encoding="utf-8") + "\n  - concept: SyntheticGadget\n    type: EntityType\n", encoding="utf-8")
    os.utime(path, ns=(before + 10**9, before + 10**9))
    assert "SyntheticGadget" in ask_agent.foundation_of(MFG, None).entities
