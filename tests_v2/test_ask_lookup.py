"""A4 of docs/plans/2026-12-01-v2-ask-ontology-lookup.md: the loop's `lookup` tool (AO-8 to AO-11, AO-23, AO-24). Fake
session and fake database: the model definitions come from the model files, the database answers only what lookup
asks. No model call, no server."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2.ask_agent import tools
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from semantic_pipeline_v2.metric_sql import _helios
from test_metric_sql_second_pass import model_defs

ROOT = Path(__file__).resolve().parents[1]
MFG, FIN = "manufacturing", "financial-services"
def store_defs(path):
    """The model's definitions as the store returns them: a field's concept_id is its HELIOS concept (semantic_store)."""
    return [{**d, "concept_id": _helios(d["source_metadata"]).get("concept")} if d["kind"] == "field" else d for d in model_defs(path)]


DEFS = {MFG: store_defs(ROOT / fd.MODELS["manufacturing"]), FIN: store_defs(ROOT / fd.MODELS["finance"])}
ORDER = "Which vendor, ship method and ship date has purchase order 4004?"
WANTED = ["from_vendor.name", "ship_method.name", "ship_date"]
ADMIN = {"id": "a", "role": "admin", "datasets": [MFG, FIN], "withheld": []}


class FakeDB:
    """Answers the statements lookup runs: the record rows, a snapshot table's date range and repeat check, a batch hash."""

    def __init__(self, rows=(), repeats=True, latest="2026-11-05"):
        self.rows, self.repeats, self.latest, self.seen = list(rows), repeats, latest, []

    def records(self):
        return [s for s in self.seen if "json_agg(t)" in s]

    def sql(self, text, **params):
        self.seen.append(text)
        if "json_agg(t)" in text:
            return json.dumps(self.rows)
        if "json_build_array(MIN" in text:
            return json.dumps(["2026-11-01", self.latest])
        if text.startswith("SELECT COALESCE(MAX(") and "sourcebatch" in text:     # the latest date within one batch
            return getattr(self, "batch_latest", None) or self.latest
        if "COUNT(*) - COUNT(DISTINCT" in text:
            return "3" if self.repeats else "0"
        if "v2_projection_load" in text:
            return "batchhash"
        return ""


@pytest.fixture(autouse=True)
def _defs(monkeypatch):
    monkeypatch.setattr(ap, "_list_metric_defs", lambda db, dataset: DEFS[dataset])
    monkeypatch.setattr(ap, "loaded_tables", lambda db, dataset: None)


def session(question, db, dataset=MFG, ws=None, who=ADMIN):
    found = fd.load(dataset, environ={fd.SWITCH: "1"})
    return Session(question, ws or load_workspace(dataset), who, database=db, foundation=found,
                   entity_keys=EntityKeys(load_workspace(dataset)))


def restricted_view(hidden="Purchasing_Vendor"):
    """The manufacturing workspace as an account sees it whose workbook part holding `hidden` is withheld."""
    ws = deepcopy(load_workspace(MFG))
    tables = [d["source_metadata"]["name"] for d in DEFS[MFG] if d["kind"] == "dataset" and d["source_metadata"]["name"] != hidden]
    ws["sources"] += [{"id": "mfg:open", "kind": "workbook", "title": "open part", "structuredImport": {"tables": [{"name": t} for t in tables]}},
                      {"id": "mfg:closed", "kind": "workbook", "title": "closed part", "access": "withheld"}]
    return ws, {"id": "r", "role": "viewer", "datasets": [MFG], "withheld": ["mfg:closed"]}


ROW = {"a1": "Synthetic Vendor One", "a2": "OVERSEAS - DELUXE", "a3": "2024-11-27"}


def test_ao8_a_typed_key_and_one_row_give_one_fact_per_attribute_with_its_sql():
    db = FakeDB([ROW])
    s = session(ORDER, db)
    out = s.lookup("PurchaseOrder", ["4004"], WANTED)
    assert "error" not in out, out
    assert [f["path"] for f in out["facts"]] == WANTED
    assert [f["value"] for f in out["facts"]] == ["Synthetic Vendor One", "OVERSEAS - DELUXE", "2024-11-27"]
    assert len(db.records()) == 1
    for f in out["facts"]:
        fact = s.facts[f["id"]]
        assert fact["sql"].startswith("SELECT") and "LIMIT 2" in fact["sql"] and fact["kind"] == "field"
        assert fact["filters"] == {"PurchaseOrderID": "4004"} and fact["lookup"]
    assert s.facts[out["facts"][0]["id"]]["definition"].endswith("field/Purchasing_Vendor/Name")


def test_a_value_a_lookup_returned_is_a_stated_filter_value_afterwards():
    s = session(ORDER, FakeDB([{"a1": 1636}]))
    out = s.lookup("PurchaseOrder", ["4004"], ["from_vendor.nr"])
    assert out["facts"][0]["value"] == 1636
    assert s.returned("1636") and not s.returned("1637")


def test_ao9_two_rows_say_the_key_does_not_identify_one_record():
    s = session(ORDER, FakeDB([ROW, {**ROW, "a1": "Synthetic Vendor Two"}]))     # a join that repeats rows
    out = s.lookup("PurchaseOrder", ["4004"], WANTED)
    assert out["error"] == tools.LOOKUP_NOT_ONE and not s.facts


def test_zero_rows_say_no_record():
    out = session(ORDER, FakeDB([])).lookup("PurchaseOrder", ["4004"], WANTED)
    assert out["error"] == tools.LOOKUP_NONE.format(entity="PurchaseOrder")


def test_ao10_a_key_value_nobody_stated_is_refused_and_no_sql_runs():
    db = FakeDB([ROW])
    out = session(ORDER, db).lookup("PurchaseOrder", ["4005"], WANTED)
    assert "was not stated by the user" in out["error"] and not db.records()


def test_ao11_a_withheld_vendor_source_gives_the_withheld_refusal_without_a_table_name():
    ws, who = restricted_view()
    db = FakeDB([ROW])
    s = session(ORDER, db, ws=ws, who=who)
    out = s.lookup("PurchaseOrder", ["4004"], ["from_vendor.name"])
    assert out["error"] == tools.WITHHELD_DATA and not db.records()
    assert "Purchasing_Vendor" not in json.dumps(s.trace)
    ok = s.lookup("PurchaseOrder", ["4004"], ["ship_date"])        # what the account may read still answers
    assert "error" not in ok, ok


def test_a_refused_path_is_told_by_its_fixed_sentence_and_its_reason_goes_to_the_trace_only():
    s = session(ORDER, FakeDB([ROW]))
    out = s.lookup("PurchaseOrder", ["4004"], ["in_year"])
    assert out["error"] == tools.LOOKUP_REFUSED["computed"]
    assert s.trace[-1]["detail"] == "computed mapping"
    unknown = s.lookup("PurchaseOrder", ["4004"], ["colour_of_the_sky"])
    assert unknown["error"] == tools.LOOKUP_PATH.format(path="colour_of_the_sky", entity="PurchaseOrder")


def test_ao24_a_restricted_account_sees_no_path_through_a_withheld_table_and_no_table_name():
    ws, who = restricted_view()
    s = session(ORDER, FakeDB(), ws=ws, who=who)
    found = s.find_concepts("purchase order vendor ship method")
    items = {x["entity"]: x for x in found.get("lookups") or ()}
    assert "PurchaseOrder" in items, found.get("lookups")
    assert "ship_date" in items["PurchaseOrder"]["paths"]
    assert not any(p.startswith("from_vendor") for x in items.values() for p in x["paths"])
    assert "Vendor" not in items
    assert "Purchasing_Vendor" not in json.dumps(found) and "Purchasing_Vendor" not in json.dumps(s.trace)


def test_find_concepts_lists_the_lookup_paths_for_an_account_with_nothing_withheld():
    s = session(ORDER, FakeDB())
    items = {x["entity"]: x for x in s.find_concepts("purchase order vendor").get("lookups") or ()}
    assert set(WANTED) <= set(items["PurchaseOrder"]["paths"]) and items["PurchaseOrder"]["identify_by"] == ["nr"]


def test_without_a_foundation_find_concepts_has_no_lookups_and_lookup_is_refused():
    s = Session(ORDER, load_workspace(MFG), ADMIN, database=FakeDB(), entity_keys=EntityKeys(load_workspace(MFG)))
    assert "lookups" not in s.find_concepts("purchase order vendor")
    assert "error" in s.lookup("PurchaseOrder", ["4004"], WANTED)


def test_lookup_counts_as_one_tool_step_like_query():
    assert "lookup" in tools.EXPLORE and tools.STAGE["lookup"] == tools.STAGE["query"]
    s = session(ORDER, FakeDB([ROW]))
    s.call("lookup", entity="PurchaseOrder", key_values=["4004"], attributes=WANTED)
    assert s.spent == 1 and s.steps_run == 1


def test_every_lookup_sentence_has_a_chinese_entry():
    from test_i18n_server_text import dictionary, shape
    keys = {shape(k) for k in dictionary()}
    texts = [*tools.LOOKUP_REFUSED.values(), tools.LOOKUP_ENTITY, tools.LOOKUP_PATH, tools.LOOKUP_KEY, tools.LOOKUP_NO_PATH,
             tools.LOOKUP_NOT_STATED, tools.LOOKUP_DATE, tools.LOOKUP_ROUTE, tools.LOOKUP_FAILED, tools.LOOKUP_NONE,
             tools.LOOKUP_NOT_ONE]
    assert set(tools.LOOKUP_REFUSED) == set(__import__("semantic_pipeline_v2.ontology_paths", fromlist=["CODES"]).CODES)
    missing = [t for t in texts if shape(t) not in keys]
    assert not missing, missing


def test_opt_in_lookup_reads_purchase_order_4004_from_the_manufacturing_tables(answer_pg, monkeypatch):
    monkeypatch.undo()          # the real definitions of the private PostgreSQL, not the offline ones
    found = fd.load(MFG, environ={fd.SWITCH: "1"})
    s = Session(ORDER, load_workspace(MFG), ADMIN, database=answer_pg, foundation=found, entity_keys=EntityKeys(load_workspace(MFG)))
    out = s.lookup("PurchaseOrder", ["4004"], WANTED + ["from_vendor.nr"])
    assert "error" not in out, out
    values = {f["path"]: f["value"] for f in out["facts"]}
    assert values["ship_date"] == "2024-11-27" and values["from_vendor.nr"] == 1636 and values["ship_method.name"], values
    assert s.returned("1636")
