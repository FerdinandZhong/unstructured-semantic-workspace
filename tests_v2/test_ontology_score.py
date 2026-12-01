"""Scorer of a produced ontology against a reference (T3.4), on small synthetic pairs."""
import copy

import pytest

from semantic_pipeline_v2 import ontology_score as sc


def onto(entities, synonyms=None):
    """entities: {name: {rel: target}}; identity is the rel 'nr' unless given as '_id'."""
    out = []
    for name, rels in entities.items():
        out.append({"concept": name, "type": "EntityType", "identify_by": rels.get("_id", ["nr"]),
                    "relationships": [{"name": r, "roles": [{"concept": t}]} for r, t in rels.items() if r != "_id"]})
    return {"name": "x", "ontology": out, "ai_context": synonyms or {}}


def mapping(rows):
    """rows: {entity: (identity {rel: field}, children {rel: (target, field)})}."""
    cms = []
    for name, (ident, children) in rows.items():
        om = {"referent_mappings": [{"relationship": r, "expression": f} for r, f in ident.items()]}
        kids = []
        for rel, (target, field) in children.items():
            if target[0].isupper() and target not in ("String", "Integer", "Decimal", "Money"):
                kids.append({"relationship": rel, "object_mapping": {"concept": target, "referent_mappings": [
                    {"relationship": "nr", "expression": field}]}})
            else:
                kids.append({"relationship": rel, "object_mapping": {"concept": target, "expression": field}})
        cms.append({"concept": name, "object_mappings": [om], "link_mappings": [{"object_mapping": om, "children": kids}]})
    return {"concept_mappings": cms}


REF_ONTO = onto({"Customer": {"nr": "Integer", "name": "String"},
                 "Order": {"nr": "Integer", "placed_by": "Customer", "amount": "Money"},
                 "Contract": {"_id": ["document"], "document": "String", "warranty": "Integer"}},
                {"concept_synonyms": {"Customer": ["customer", "客户"]},
                 "relationship_synonyms": {"Order.amount": ["order amount", "订单金额"]}})
REF_MAP = mapping({"Customer": ({"nr": "C.ID"}, {"name": ("String", "C.Name")}),
                   "Order": ({"nr": "O.ID"}, {"placed_by": ("Customer", "O.CustID"), "amount": ("Money", "O.Amt")})})
REF_EVIDENCE = {"evidence_mappings": [{"relationship": "Contract.warranty"}]}
REF_CONCEPTS = {"Contract.warranty": {"doc:warranty"}}
REF = {"ontology": REF_ONTO, "model_mapping": REF_MAP, "evidence_mapping": REF_EVIDENCE}


def test_identical_scores_one():
    prod = {**copy.deepcopy(REF), "evidence_mapping": {"evidence_mappings": [
        {"relationship": "Contract.warranty", "concept": "doc:warranty"}]}}
    s = sc.score(prod, REF, REF_CONCEPTS)
    assert s["entity_recall"] == s["entity_precision"] == s["identity_recall"] == 1.0
    assert s["field_right_share"] == s["field_recall"] == 1.0
    assert s["document_recall"] == 1.0
    assert s["synonym_term_recall"] == {"en": 1.0, "zh": 1.0}


def test_matching_is_by_mapped_fields_not_by_name():
    prod = {"ontology": onto({"Client": {"nr": "Integer", "label": "String"},
                              "Purchase": {"nr": "Integer", "buyer": "Client", "amount": "Decimal"}}),
            "model_mapping": mapping({"Client": ({"nr": "C.ID"}, {"label": ("String", "C.Name")}),
                                      "Purchase": ({"nr": "O.ID"}, {"buyer": ("Client", "O.CustID"),
                                                                    "amount": ("Decimal", "O.Amt")})}),
            "evidence_mapping": {"evidence_mappings": []}}
    s = sc.score(prod, REF, REF_CONCEPTS)
    assert s["entity_recall"] == 1.0 and s["identity_recall"] == 1.0
    assert s["field_right_share"] == 1.0   # same field, owner and target counterpart
    assert s["document_recall"] == 0.0


def test_wrong_identity_and_wrong_target_count_against():
    prod = {"ontology": onto({"Customer": {"_id": ["batch", "nr"], "batch": "String", "nr": "Integer",
                                           "name": "String"},
                              "Order": {"nr": "Integer", "placed_by": "Integer", "amount": "Money"},
                              "AuditRow": {"nr": "Integer"}}),
            "model_mapping": mapping({"Customer": ({"batch": "C.Batch", "nr": "C.ID"}, {"name": ("String", "C.Name")}),
                                      "Order": ({"nr": "O.ID"}, {"placed_by": ("Integer", "O.CustID"),
                                                                 "amount": ("Money", "O.Amt")}),
                                      "AuditRow": ({"nr": "A.ID"}, {})}),
            "evidence_mapping": {"evidence_mappings": []}}
    s = sc.score(prod, REF, REF_CONCEPTS)
    assert s["entity_recall"] == 1.0 and s["identity_recall"] == 0.5
    assert s["entity_precision"] == pytest.approx(2 / 3, abs=1e-3)
    assert s["field_right_share"] == pytest.approx(2 / 3, abs=1e-3)   # placed_by holds an Integer, not the Customer


def test_synonym_coverage_per_language():
    prod = copy.deepcopy(REF)
    prod["ontology"]["ai_context"] = {"concept_synonyms": {"Customer": ["Customer", "client"]}}
    s = sc.score(prod, REF, REF_CONCEPTS)
    assert s["synonym_term_recall"] == {"en": 0.5, "zh": 0.0}
    assert s["synonym_element_coverage"]["en"] == pytest.approx(1 / 10, abs=1e-3)   # 3 entity types + 7 relationships


def test_stability_is_the_share_of_elements_in_every_run():
    a = copy.deepcopy(REF)
    b = copy.deepcopy(REF)
    b["model_mapping"]["concept_mappings"][1]["link_mappings"][0]["children"].pop()   # Order.amount gone
    assert sc.stability([a, a]) == 1.0
    assert sc.stability([a, b]) == pytest.approx(4 / 5, abs=1e-3)   # 2 entity types + 3 mapped fields


def test_coverage_table_names_catalog_concepts_per_relationship():
    text = ("| Catalog concept | Label | Type | Ontology element | Note |\n| --- | --- | --- | --- | --- |\n"
            "| `doc:warranty-duration` | w | obligation | Contract.warranty_period | x |\n"
            "| `doc:party` | p | party | Contract.with_customer, Contract.with_vendor | |\n"
            "| `bom` | b | attribute | not modelled | Add Product.has_component later. |\n")
    got = sc.coverage_concepts(text)
    assert got == {"Contract.warranty_period": {"doc:warranty-duration"}, "Contract.with_customer": {"doc:party"},
                   "Contract.with_vendor": {"doc:party"}}
