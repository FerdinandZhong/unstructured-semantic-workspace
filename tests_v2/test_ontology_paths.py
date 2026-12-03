"""A2 of docs/plans/2026-12-01-v2-ask-ontology-lookup.md: attribute paths of an entity type from the given ontology and
model mapping, every link hop checked against the semantic model (AO-3, AO-4, AO-5, AO-15). Offline: the real given
files of both datasets, and small hand-made foundations for the refusals."""
from pathlib import Path
import re

import pytest

from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2 import ontology_paths as op
from test_metric_sql_second_pass import model_defs

ROOT = Path(__file__).resolve().parents[1]
ON = {"V2_FOUNDATION": "1"}
MFG_DEFS = model_defs(ROOT / fd.MODELS["manufacturing"])
FIN_DEFS = model_defs(ROOT / fd.MODELS["finance"])


def given(dataset):
    found = fd.load(dataset, environ=ON)
    assert found is not None, dataset
    return found


# ---------------------------------------------------------------- real given foundations

def test_ao3_purchase_order_paths_resolve_to_fields_and_declared_joins():
    got = op.paths(given("manufacturing"), MFG_DEFS, "PurchaseOrder")
    assert got["table"] == "Purchasing_PurchaseOrderHeader"
    assert got["identity"] == ["Purchasing_PurchaseOrderHeader.PurchaseOrderID"]
    a = got["attributes"]
    assert a["ship_date"]["field"] == "Purchasing_PurchaseOrderHeader.ShipDate" and a["ship_date"]["cast"] == "DATE"
    assert a["ship_date"]["joins"] == []
    assert a["from_vendor.name"]["field"] == "Purchasing_Vendor.Name"
    assert a["from_vendor.name"]["joins"] == [["Purchasing_PurchaseOrderHeader", "Purchasing_Vendor", [["VendorID", "BusinessEntityID"]]]]
    assert a["ship_method.name"]["field"] == "Purchasing_ShipMethod.Name"
    assert a["ship_method.name"]["joins"] == [["Purchasing_PurchaseOrderHeader", "Purchasing_ShipMethod", [["ShipMethodID", "ShipMethodID"]]]]
    assert a["from_vendor.nr"]["field"] == "Purchasing_Vendor.BusinessEntityID"
    assert a["subtotal"]["cast"] is None and a["subtotal"]["expression"] == "Purchasing_PurchaseOrderHeader.SubTotal"
    refused = {r["path"]: r["reason"] for r in got["refused"]}
    assert refused["in_year"] == "computed mapping"           # EXTRACT(YEAR FROM ...) is not guessed
    assert "in_year" not in a


def test_a_link_two_hops_away_resolves_through_two_declared_joins():
    got = op.paths(given("manufacturing"), MFG_DEFS, "PurchaseOrderLine")
    two = got["attributes"]["in_order.from_vendor.name"]
    assert two["field"] == "Purchasing_Vendor.Name"
    assert [j[:2] for j in two["joins"]] == [["Purchasing_PurchaseOrderDetail", "Purchasing_PurchaseOrderHeader"],
                                             ["Purchasing_PurchaseOrderHeader", "Purchasing_Vendor"]]
    assert not any(p.count(".") > 2 for p in got["attributes"])       # never deeper than two links


def test_an_entity_type_without_a_table_mapping_yields_no_paths_and_a_reason():
    got = op.paths(given("manufacturing"), MFG_DEFS, "Contract")
    assert got["table"] is None and got["attributes"] == {} and got["refused"][0]["reason"]


def test_ao15_finance_has_a_linked_path_that_resolves():
    found = given("finance")
    linked = {e: [p for p, x in op.paths(found, FIN_DEFS, e)["attributes"].items() if x["joins"]] for e in found.bound}
    assert any(linked.values()), linked
    for e, ps in linked.items():
        for p in ps:
            for frm, to, pairs in op.paths(found, FIN_DEFS, e)["attributes"][p]["joins"]:
                assert pairs, (e, p)


def test_ao15_the_module_holds_no_dataset_table_field_or_entity_name():
    text = (ROOT / "semantic_pipeline_v2/ontology_paths.py").read_text(encoding="utf-8")
    names = {"manufacturing", "finance", "financial-services"}
    for found, defs in ((given("manufacturing"), MFG_DEFS), (given("finance"), FIN_DEFS)):
        names |= set(found.entities)
        names |= {d["source_id"].split("/")[-1] for d in defs if d["kind"] in ("dataset", "field")}
    held = sorted(n for n in names if len(n) > 3 and re.search(rf"(?<![A-Za-z_]){re.escape(n)}(?![A-Za-z_])", text))
    assert not held, held


# ---------------------------------------------------------------- hand-made foundations: refusals

def _onto(link_multiplicity="ManyToOne"):
    return {"ontology": [
        {"concept": "Order", "type": "EntityType", "identify_by": ["nr"], "relationships": [
            {"name": "nr", "roles": [{"concept": "Nr"}], "multiplicity": "OneToOne"},
            {"name": "by_party", "roles": [{"concept": "Party"}], "multiplicity": link_multiplicity},
            {"name": "total", "roles": [{"concept": "Amount"}], "multiplicity": "ManyToOne"},
            {"name": "net", "roles": [{"concept": "Amount"}], "multiplicity": "ManyToOne"}]},
        {"concept": "Party", "type": "EntityType", "identify_by": ["nr"], "relationships": [
            {"name": "nr", "roles": [{"concept": "Nr"}], "multiplicity": "OneToOne"},
            {"name": "name", "roles": [{"concept": "String"}], "multiplicity": "ManyToOne"}]}]}


def _mapping():
    return {"concept_mappings": [
        {"concept": "Order", "object_mappings": [{"referent_mappings": [{"relationship": "nr", "expression": "T_Order.OrderID"}]}],
         "link_mappings": [{"object_mapping": {"referent_mappings": [{"relationship": "nr", "expression": "T_Order.OrderID"}]},
                            "children": [
             {"relationship": "by_party", "object_mapping": {"concept": "Party", "referent_mappings": [
                 {"relationship": "nr", "expression": "T_Order.PartyID"}]}},
             {"relationship": "total", "object_mapping": {"concept": "Amount", "expression": "T_Order.Total"}},
             {"relationship": "net", "object_mapping": {"concept": "Amount", "expression": "T_Order.Total - T_Order.Tax"}}]}]},
        {"concept": "Party", "object_mappings": [{"referent_mappings": [{"relationship": "nr", "expression": "T_Party.PartyID"}]}],
         "link_mappings": [{"object_mapping": {"referent_mappings": [{"relationship": "nr", "expression": "T_Party.PartyID"}]},
                            "children": [{"relationship": "name", "object_mapping": {"concept": "String", "expression": "T_Party.Name"}}]}]}]}


def _defs(*relationships):
    defs = [{"kind": "dataset", "source_id": "x/dataset/T_Order", "source_metadata": {"name": "T_Order", "primary_key": ["OrderID"]}},
            {"kind": "dataset", "source_id": "x/dataset/T_Party", "source_metadata": {"name": "T_Party", "primary_key": ["PartyID"]}}]
    for t, cols in (("T_Order", ("OrderID", "PartyID", "PartyName", "Total", "Tax")), ("T_Party", ("PartyID", "Name"))):
        defs += [{"kind": "field", "source_id": f"x/field/{t}/{c}", "expression": [{"dialect": "ANSI_SQL", "expression": c}],
                  "source_metadata": {}} for c in cols]
    defs += [{"kind": "relationship", "source_id": f"x/relationship/r{i}", "source_metadata": r} for i, r in enumerate(relationships)]
    return defs


DECLARED = {"from": "T_Order", "to": "T_Party", "from_columns": ["PartyID"], "to_columns": ["PartyID"]}


def test_the_hand_made_foundation_resolves_when_the_model_declares_the_join():
    got = op.paths(fd.Foundation(_onto(), _mapping()), _defs(DECLARED), "Order")
    assert got["attributes"]["by_party.name"]["joins"] == [["T_Order", "T_Party", [["PartyID", "PartyID"]]]]
    assert {r["path"]: r["reason"] for r in got["refused"]}["net"] == "computed mapping"


def test_ao4_a_link_whose_foreign_key_the_model_does_not_declare_is_refused_with_the_reason():
    got = op.paths(fd.Foundation(_onto(), _mapping()), _defs(), "Order")
    refused = {r["path"]: r["reason"] for r in got["refused"]}
    assert "does not declare" in refused["by_party"], refused
    assert not any(p.startswith("by_party") for p in got["attributes"])
    assert "total" in got["attributes"]          # what needs no join is still offered


def test_ao4_a_declared_join_on_other_columns_than_the_ontology_link_is_refused():
    onto, mapping = _onto(), _mapping()
    mapping["concept_mappings"][0]["link_mappings"][0]["children"][0]["object_mapping"]["referent_mappings"][0]["expression"] = "T_Order.Tax"
    got = op.paths(fd.Foundation(onto, mapping), _defs(DECLARED), "Order")
    assert "other columns" in {r["path"]: r["reason"] for r in got["refused"]}["by_party"]


def test_ao5_a_link_that_does_not_end_on_the_primary_key_of_the_target_is_refused():
    off_key = {"from": "T_Order", "to": "T_Party", "from_columns": ["PartyName"], "to_columns": ["Name"]}
    got = op.paths(fd.Foundation(_onto(), _mapping()), _defs(off_key), "Order")
    refused = {r["path"]: r["reason"] for r in got["refused"]}
    assert "primary key" in refused["by_party"], refused
    assert not any(p.startswith("by_party") for p in got["attributes"])


def test_a_link_the_ontology_does_not_call_many_to_one_is_not_followed():
    got = op.paths(fd.Foundation(_onto(link_multiplicity="OneToMany"), _mapping()), _defs(DECLARED), "Order")
    assert "by_party" in {r["path"] for r in got["refused"]}
    assert not any(p.startswith("by_party") for p in got["attributes"])


# ---------------------------------------------------------------- released additions

def test_released_additions_without_a_table_mapping_add_nothing():
    """Today's releases: added entity types are document-only (the release keeps the given mapping as it is)."""
    found = given("manufacturing")
    added = {"concept": "Inspection", "type": "EntityType", "identify_by": ["nr"],
             "relationships": [{"name": "nr", "roles": [{"concept": "String"}], "multiplicity": "OneToOne"}]}
    release = {"ontology": {**found.ontology, "ontology": [*found.ontology["ontology"], added]}, "model_mapping": found.mapping}
    assert op.paths(found, MFG_DEFS, "PurchaseOrder", release) == op.paths(found, MFG_DEFS, "PurchaseOrder")
    got = op.paths(found, MFG_DEFS, "Inspection", release)
    assert got["table"] is None and got["attributes"] == {} and got["refused"]


def test_a_released_addition_with_a_table_mapping_is_merged():
    onto, mapping = _onto(), _mapping()
    base = fd.Foundation({"ontology": [onto["ontology"][0]]}, {"concept_mappings": [mapping["concept_mappings"][0]]})
    release = {"ontology": onto, "model_mapping": mapping}
    assert "by_party.name" not in op.paths(base, _defs(DECLARED), "Order")["attributes"]
    assert op.paths(base, _defs(DECLARED), "Order", release)["attributes"]["by_party.name"]["field"] == "T_Party.Name"


# ---------------------------------------------------------------- fix round (review of 1 December): m2, m3

def test_m2_a_link_in_the_identity_is_offered_as_its_key_value_and_as_a_followable_link():
    got = op.paths(given("manufacturing"), MFG_DEFS, "VendorProduct")
    a = got["attributes"]
    assert a["vendor"]["field"] == "Purchasing_ProductVendor.BusinessEntityID" and a["vendor"]["joins"] == []
    assert a["vendor.name"]["field"] == "Purchasing_Vendor.Name"
    assert a["vendor.name"]["joins"][0][:2] == ["Purchasing_ProductVendor", "Purchasing_Vendor"]
    assert a["product.name"]["field"] == "Production_Product.Name"


def test_m3_a_path_cut_at_the_depth_limit_is_refused_with_the_reason():
    got = op.paths(given("manufacturing"), MFG_DEFS, "SalesOrderLine")
    refused = {r["path"]: r for r in got["refused"]}
    assert refused["in_order.placed_by.via_store"]["code"] == "depth", refused.get("in_order.placed_by.via_store")
    assert "two links" in refused["in_order.placed_by.via_store"]["reason"]
    assert not any(p.startswith("in_order.placed_by.via_store") for p in got["attributes"])


def test_every_refusal_carries_one_reason_code_of_the_fixed_set():
    for dataset, defs in (("manufacturing", MFG_DEFS), ("finance", FIN_DEFS)):
        found = given(dataset)
        for e in found.entities:
            for r in op.paths(found, defs, e)["refused"]:
                assert r["code"] in op.CODES and r["reason"], (dataset, e, r)
