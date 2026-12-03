"""A3 of docs/plans/2026-12-01-v2-ask-ontology-lookup.md: `metric_sql.record_sql`, one guarded SELECT of several
attributes of one record along declared joins (AO-6, AO-7). SQL-string tests offline; one opt-in case runs the
statement on the manufacturing tables of the private PostgreSQL (`answer_pg`, V2_PG_BIN)."""
import json
from pathlib import Path

import pytest

from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2 import ontology_paths as op
from semantic_pipeline_v2.metric_sql import ClarificationNeeded, _dataset_schema, _record_checked, record_sql
from test_metric_sql_second_pass import model_defs

ROOT = Path(__file__).resolve().parents[1]
MFG_DEFS = model_defs(ROOT / fd.MODELS["manufacturing"])
SCHEMA = _dataset_schema("manufacturing")
HEADER = "Purchasing_PurchaseOrderHeader"
WANTED = ("from_vendor.name", "ship_method.name", "ship_date")


def order_attributes():
    found = fd.load("manufacturing", environ={"V2_FOUNDATION": "1"})
    attrs = op.paths(found, MFG_DEFS, "PurchaseOrder")["attributes"]
    return [attrs[p] for p in WANTED]


def test_ao6_one_select_two_declared_joins_limit_2_and_no_aggregate():
    got = record_sql("manufacturing", HEADER, {"PurchaseOrderID": "4004"}, order_attributes(), MFG_DEFS)
    flat = " ".join(got["sql"].split())
    assert flat.count("SELECT") == 1 and flat.count(" JOIN ") == 2
    assert f"FROM {SCHEMA}.purchasing_purchaseorderheader" in flat
    assert "ON purchasing_purchaseorderheader.vendorid = purchasing_vendor.businessentityid" in flat
    assert "ON purchasing_purchaseorderheader.shipmethodid = purchasing_shipmethod.shipmethodid" in flat
    assert "WHERE purchasing_purchaseorderheader.purchaseorderid = '4004'" in flat
    assert "CAST(purchasing_purchaseorderheader.shipdate AS DATE)" in flat
    assert flat.endswith("LIMIT 2")
    assert not any(w in flat.upper() for w in ("COUNT(", "SUM(", "MIN(", "MAX(", "AVG(", "GROUP BY", "DISTINCT"))
    assert got["columns"] == {"a1": "from_vendor.name", "a2": "ship_method.name", "a3": "ship_date"}
    assert got["tables"] == {"purchasing_purchaseorderheader", "purchasing_vendor", "purchasing_shipmethod"}


def test_a_key_value_is_bound_as_the_module_binds_filter_values_and_the_guard_still_holds():
    got = record_sql("manufacturing", HEADER, {"PurchaseOrderID": "4004' OR '1'='1"}, order_attributes(), MFG_DEFS)
    assert "purchaseorderid = '4004'' OR ''1''=''1'" in got["sql"]


def test_a_key_or_table_outside_the_model_is_refused():
    with pytest.raises(ValueError):
        record_sql("manufacturing", HEADER, {"NoSuchColumn": "1"}, order_attributes(), MFG_DEFS)
    with pytest.raises(ValueError):
        record_sql("manufacturing", "No_Such_Table", {"PurchaseOrderID": "1"}, order_attributes(), MFG_DEFS)
    with pytest.raises(ValueError):
        record_sql("manufacturing", HEADER, {}, order_attributes(), MFG_DEFS)


def _defs(*edges):
    defs = []
    for t in ("A", "B", "C", "D"):
        defs.append({"kind": "dataset", "source_id": f"x/dataset/{t}", "source_metadata": {"name": t, "primary_key": ["id"]}})
        defs += [{"kind": "field", "source_id": f"x/field/{t}/{c}", "expression": [{"dialect": "ANSI_SQL", "expression": c}],
                  "source_metadata": {}} for c in ("id", "b_id", "c_id", "d_id", "name")]
    defs += [{"kind": "relationship", "source_id": f"x/relationship/{a}{b}", "source_metadata": {
        "from": a, "to": b, "from_columns": [f"{b.lower()}_id"], "to_columns": ["id"]}} for a, b in edges]
    return defs


def test_ao7_two_equal_paths_to_a_target_give_the_clarification_naming_both():
    attr = {"path": "d.name", "field": "D.name", "cast": None}         # no hops given: the one shortest declared path
    with pytest.raises(ClarificationNeeded) as err:
        record_sql("x", "A", {"id": "1"}, [attr], _defs(("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")))
    assert "A > B > D" in str(err.value) and "A > C > D" in str(err.value)


TWO_HOPS = [["A", "B", [["b_id", "id"]]], ["B", "D", [["d_id", "id"]]]]


def test_i1_the_ontology_s_own_hops_are_followed_even_when_the_model_declares_a_shorter_route():
    attr = {"path": "via_b.to_d.name", "field": "D.name", "cast": None, "joins": TWO_HOPS}
    got = record_sql("x", "A", {"id": "1"}, [attr], _defs(("A", "B"), ("B", "D"), ("A", "D")))
    flat = " ".join(got["sql"].split())
    assert "JOIN v2_facts_x.b ON a.b_id = b.id JOIN v2_facts_x.d ON b.d_id = d.id" in flat
    assert "ON a.d_id" not in flat


def test_the_ontology_path_that_is_the_model_s_path_compiles():
    attr = {"path": "via_b.to_d.name", "field": "D.name", "cast": None, "joins": TWO_HOPS}
    got = record_sql("x", "A", {"id": "1"}, [attr], _defs(("A", "B"), ("B", "D")))
    flat = " ".join(got["sql"].split())
    assert "JOIN v2_facts_x.b ON a.b_id = b.id JOIN v2_facts_x.d ON b.d_id = d.id" in flat


def test_m4_given_hops_are_checked_a_hop_the_model_does_not_declare_or_hops_that_miss_the_field_are_refused():
    undeclared = {"path": "via_b.to_d.name", "field": "D.name", "cast": None, "joins": TWO_HOPS}
    with pytest.raises(ClarificationNeeded):
        record_sql("x", "A", {"id": "1"}, [undeclared], _defs(("A", "B"), ("A", "D")))       # B > D not declared
    short = {"path": "d.name", "field": "D.name", "cast": None, "joins": []}
    with pytest.raises(ValueError):
        record_sql("x", "A", {"id": "1"}, [short], _defs(("A", "D")))                         # no hop reaches D
    elsewhere = {"path": "via_b.name", "field": "D.name", "cast": None, "joins": TWO_HOPS[:1]}
    with pytest.raises(ValueError):
        record_sql("x", "A", {"id": "1"}, [elsewhere], _defs(("A", "B"), ("B", "D")))         # the hops end on B


def test_m4_a_key_value_of_none_is_refused_not_written():
    with pytest.raises(ValueError):
        record_sql("manufacturing", HEADER, {"PurchaseOrderID": None}, order_attributes(), MFG_DEFS)


def test_ao20_every_path_of_both_real_foundations_compiles():
    for dataset, defs in (("manufacturing", MFG_DEFS), ("finance", model_defs(ROOT / fd.MODELS["finance"]))):
        found = fd.load(dataset, environ={"V2_FOUNDATION": "1"})
        failed, offered = [], 0
        for e in found.entities:
            got = op.paths(found, defs, e)
            if not got["table"]:
                continue
            key = {f.split(".", 1)[1]: "1" for f in got["identity"]}
            for path, attr in got["attributes"].items():
                offered += 1
                try:
                    record_sql(dataset, got["table"], key, [attr], defs)
                except (ClarificationNeeded, ValueError) as err:
                    failed.append((e, path, str(err)[:120]))
        assert offered > 100 and not failed, failed[:5]


def test_ao21_the_final_check_refuses_an_aggregate_projection_or_a_wrong_alias():
    got = record_sql("manufacturing", HEADER, {"PurchaseOrderID": "4004"}, order_attributes(), MFG_DEFS)
    _record_checked(got["sql"], 3, got["tables"], MFG_DEFS)          # the statement record_sql returns passes
    counted = got["sql"].replace("purchasing_vendor.name AS a1", "COUNT(purchasing_vendor.name) AS a1")
    renamed = got["sql"].replace("AS a2", "AS a7")
    for bad in (counted, renamed, got["sql"].replace("LIMIT 2", "LIMIT 3")):
        assert bad != got["sql"]
        with pytest.raises(ValueError):
            _record_checked(bad, 3, got["tables"], MFG_DEFS)


def test_opt_in_the_statement_runs_on_the_manufacturing_tables(answer_pg):
    got = record_sql("manufacturing", HEADER, {"PurchaseOrderID": "4004"}, order_attributes(), MFG_DEFS)
    rows = json.loads(answer_pg.sql(f"SELECT COALESCE(json_agg(t), '[]') FROM ({got['sql']}) t;") or "[]")
    assert len(rows) == 1, rows
    named = {got["columns"][k]: v for k, v in rows[0].items()}
    assert named["from_vendor.name"] and named["ship_method.name"] and str(named["ship_date"]).startswith("2024-11-27"), named
