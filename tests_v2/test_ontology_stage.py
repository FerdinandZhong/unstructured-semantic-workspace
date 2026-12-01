"""Pipeline B, ontology stage (T3.4, T3.4b). Model replies are hand-written test doubles, never recordings.

The tiny models and catalogs here are synthetic. No reference ontology is read.
"""
import copy
import json
from pathlib import Path

import pytest
import yaml

from semantic_pipeline_v2 import ontology as on
from semantic_pipeline_v2.interpreter import ChatError

ROOT = Path(__file__).resolve().parents[1]
AUDIT = [{"vendor_name": "HELIOS", "data": json.dumps({"role": "audit"})}]


def _field(name, datatype, description=None, ext=None):
    f = {"name": name, "datatype": datatype, "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": name}]}}
    if description:
        f["description"] = description
    if ext:
        f["custom_extensions"] = ext
    return f


MODEL = {
    "version": "0.2.0.dev0", "name": "shop_demo",
    "datasets": [
        {"name": "Shop_Customer", "source": "shop.customer", "primary_key": ["CustomerID"],
         "description": "One customer account.",
         "fields": [
             _field("CustomerID", "Integer", "Key of the customer."),
             _field("Tier", "String", "Customer tier.",
                    [{"vendor_name": "HELIOS", "data": json.dumps({"values": {"Gold": "", "Basic": ""}})}]),
         ]},
        {"name": "Shop_Order", "source": "shop.order", "primary_key": ["OrderID"],
         "description": "One sales order.",
         "fields": [_field("OrderID", "Integer"), _field("CustomerID", "Integer"), _field("Amount", "Decimal"),
                    _field("ModifiedDate", "Date", "Last change of the row.", AUDIT)]},
    ],
    "relationships": [{"name": "FK_Order_Customer", "from": "Shop_Order", "to": "Shop_Customer",
                       "from_columns": ["CustomerID"], "to_columns": ["CustomerID"]}],
    "metrics": [{"name": "large_orders", "description": "Orders above 500.",
                 "expression": {"dialects": [{"dialect": "ANSI_SQL",
                                              "expression": "COUNT(CASE WHEN Shop_Order.Amount > 500 THEN 1 END)"}]}}],
}
CATALOG = [
    {"id": "order_amount", "label": "Order amount", "type": "measure", "unit": None, "origin": "both",
     "status": "proposed", "definition": "Value of an order.", "synonyms": ["order value"], "examples": [],
     "links": [{"definition_id": "shop:definition:shop_demo/field/Shop_Order/Amount", "predicate": "exactMatch",
                "status": "proposed"}],
     "evidence": {"chunks": ["c1"], "catalog_version": "cat-1"}},
    {"id": "doc:warranty-duration", "label": "warranty duration", "type": "measure", "unit": "months",
     "origin": "document", "status": "proposed", "definition": "Months of warranty an agreement grants.",
     "synonyms": ["warranty period"], "examples": ["warranty of 12 months"], "links": [],
     "evidence": {"chunks": ["c2", "c3"], "catalog_version": "cat-1"}},
    {"id": "doc:delivery-duty", "label": "delivery obligation", "type": "obligation", "unit": None,
     "origin": "document", "status": "proposed", "definition": "The seller must deliver on time.", "examples": [],
     "links": [], "evidence": {"chunks": ["c4"], "catalog_version": "cat-1"}},
    {"id": "doc:buyer", "label": "buyer party", "type": "party", "unit": None, "origin": "document",
     "status": "proposed", "definition": "The buyer of an agreement.", "examples": [],
     "links": [{"definition_id": "shop:definition:shop_demo/field/Shop_Customer/CustomerID",
                "predicate": "relatedMatch", "status": "proposed"}],
     "evidence": {"chunks": ["c5"], "catalog_version": "cat-1"}},
    {"id": "doc:seller", "label": "seller party", "type": "party", "unit": None, "origin": "document",
     "status": "proposed", "definition": "The seller of an agreement.", "examples": [], "links": [],
     "evidence": {"chunks": ["c6"], "catalog_version": "cat-1"}},
]

TABLE_N = {
    "value_types": [{"name": "Money", "extends": "Decimal", "description": "An amount."},
                    {"name": "CustomerTier", "extends": "String"}],
    "entities": [
        {"name": "Customer", "description": "A customer.", "identify_by": ["nr"], "relationships": [
            {"name": "nr", "field": "Shop_Customer.CustomerID", "verbalizes": "{Customer} is identified by {Integer}"},
            {"name": "tier", "field": "Shop_Customer.Tier", "value_type": "CustomerTier",
             "verbalizes": "{Customer} has tier {CustomerTier}"}]},
        {"name": "Order", "description": "An order.", "identify_by": ["nr"], "relationships": [
            {"name": "nr", "field": "Shop_Order.OrderID", "verbalizes": "{Order} is identified by {Integer}"},
            {"name": "placed_by", "entity": "Customer", "fields": ["Shop_Order.CustomerID"],
             "verbalizes": "{Order} is placed by {Customer}"},
            {"name": "amount", "field": "Shop_Order.Amount", "value_type": "Money",
             "verbalizes": "{Order} has amount {Money}"},
            {"name": "changed_on", "field": "Shop_Order.ModifiedDate"}]},
    ]}
ANSWERS = {   # variant S: one small answer per skeleton entity
    "ShopCustomer": {"name": "Customer", "description": "A customer.", "kind": "business", "identity": ["customerid"],
                     "same_as": None, "relationships": {"customerid": "nr"}, "value_types": {"tier": "CustomerTier"}},
    "ShopOrder": {"name": "Order", "kind": "business", "identity": ["orderid"], "same_as": None,
                  "relationships": {"orderid": "nr", "shop_customer": "placed_by"}, "value_types": {"amount": "Money"}},
}
DOCS = {
    "value_types": [{"name": "MonthCount", "extends": "Integer"}],
    "entities": [{"name": "Agreement", "description": "An agreement held as a document.", "identify_by": ["document"],
                  "relationships": [
                      {"name": "document", "value_type": "String", "concept": None,
                       "verbalizes": "{Agreement} is held in {String}"},
                      {"name": "with_customer", "entity": "Customer", "concept": None,
                       "verbalizes": "{Agreement} is made with {Customer}"},
                      {"name": "warranty_period", "value_type": "MonthCount", "concept": "doc:warranty-duration",
                       "verbalizes": "{Agreement} gives a warranty of {MonthCount} months"}]}],
    "attach": [],
    "rules": [{"kind": "subtype", "name": "LargeOrder", "extends": "Order", "expression": "Order.amount > 500",
               "source": "metric:large_orders", "description": "An order above 500."}],
}


def synonyms_for(elements):
    out = {"instructions": "Totals come from tables. 合同条款来自文件。", "concept_synonyms": {},
           "relationship_synonyms": {}, "value_synonyms": {}}
    for e in elements:
        terms = [e["name"].replace("_", " ").replace(".", " ").lower(), "词" + e["name"]]
        if e["kind"] == "entity":
            out["concept_synonyms"][e["name"]] = terms
        elif e["kind"] == "relationship":
            out["relationship_synonyms"][e["name"]] = terms
        elif e.get("values"):
            out["value_synonyms"][e["name"]] = {v: [v.lower(), "值" + v] for v in e["values"]}
    return out


class FakeChat:
    """Scripted replies by task. `table` and `docs` may be lists (one reply per call); `entity` maps a skeleton entity
    to its answer, an exception to raise, or a list of raw replies."""

    def __init__(self, table=TABLE_N, docs=DOCS, syn=None, entity=None, obligations=None):
        self.replies = {"ontology-table": table if isinstance(table, list) else [table],
                        "ontology-documents": docs if isinstance(docs, list) else [docs]}
        self.syn, self.entity, self.calls = syn, dict(ANSWERS if entity is None else entity), []
        self.obligations = obligations or {}

    def complete(self, system, user):
        payload = json.loads(user)
        self.calls.append(payload)
        task = payload["task"]
        if task == "ontology-obligations":
            return json.dumps({"answers": {c["id"]: self.obligations[c["id"]] for c in payload["concepts"]
                                           if c["id"] in self.obligations}}, ensure_ascii=False)
        if task == "ontology-synonyms":
            return json.dumps(self.syn(payload) if self.syn else synonyms_for(payload["elements"]),
                              ensure_ascii=False)
        if task == "ontology-entity":
            answer = self.entity.get(payload["entity"], {})
            if isinstance(answer, Exception):
                raise answer
            return json.dumps(answer, ensure_ascii=False)
        queue = self.replies[task]
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)


def build(variant, chat, model=MODEL, catalog=CATALOG):
    return on.build_ontology("shop", model, catalog, chat, variant)


def concepts_of(out):
    return {c["concept"]: c for c in out["ontology"]["ontology"]}


def children_of(out, concept):
    cm = next(m for m in out["model_mapping"]["concept_mappings"] if m["concept"] == concept)
    return {c["relationship"]: c["object_mapping"] for c in (cm.get("link_mappings") or [{}])[0].get("children", [])}


# ---------------------------------------------------------------- switch

def test_switch_off_by_default_and_values():
    assert on.ontology_variant({}) is None
    assert on.ontology_variant({"V2_ONTOLOGY": "0"}) is None
    assert on.ontology_variant({"V2_ONTOLOGY": "1"}) == on.DEFAULT_VARIANT == "skeleton"   # user, 26 November
    assert on.ontology_variant({"V2_ONTOLOGY": "skeleton"}) == "skeleton"
    assert on.ontology_variant({"V2_ONTOLOGY": "model"}) == "model"
    with pytest.raises(ValueError):
        on.ontology_variant({"V2_ONTOLOGY": "maybe"})


def test_catalog_hook_does_nothing_when_switch_is_off():
    result = {"concepts": CATALOG}
    assert on.attach_to_catalog(result, "shop", MODEL, None, {}) is result
    assert "ontology" not in result


# ---------------------------------------------------------------- variant N (no skeleton)

def test_model_variant_builds_three_documents():
    out = build("model", FakeChat())
    assert out["status"] == "accepted", out["errors"]
    onto, mapping, evidence = out["ontology"], out["model_mapping"], out["evidence_mapping"]
    concepts = concepts_of(out)
    assert concepts["Customer"]["identify_by"] == ["nr"]
    placed = next(r for r in concepts["Order"]["relationships"] if r["name"] == "placed_by")
    assert placed["roles"] == [{"concept": "Customer"}] and placed["multiplicity"] == "ManyToOne"
    assert concepts["LargeOrder"] == {"concept": "LargeOrder", "type": "EntityType", "description": "An order above 500.",
                                      "extends": ["Order"], "derived_by": ["Order.amount > 500"]}
    order = next(m for m in mapping["concept_mappings"] if m["concept"] == "Order")
    assert order["object_mappings"] == [{"referent_mappings": [{"relationship": "nr", "expression": "Shop_Order.OrderID"}]}]
    children = children_of(out, "Order")
    assert children["placed_by"] == {"concept": "Customer", "referent_mappings": [
        {"relationship": "nr", "expression": "Shop_Order.CustomerID"}]}
    assert children["amount"] == {"concept": "Money", "expression": "Shop_Order.Amount"}
    assert "changed_on" not in children   # an audit field: removed by code in both variants
    assert "Agreement" not in {m["concept"] for m in mapping["concept_mappings"]}   # document-only
    rows = {e["relationship"]: e for e in evidence["evidence_mappings"]}
    assert rows["Agreement.warranty_period"]["concept"] == "doc:warranty-duration"
    assert rows["Agreement.warranty_period"]["passages"] == ["c2", "c3"]
    assert rows["Agreement.warranty_period"]["unit"] == "months"
    assert rows["Order.amount"]["concept"] == "order_amount"   # attached by code through the exactMatch link
    assert rows["Order.amount"]["compare_with"] == "Order.amount"
    ctx = onto["ai_context"]
    assert ctx["concept_synonyms"]["Customer"] and ctx["relationship_synonyms"]["Order.placed_by"]
    assert ctx["value_synonyms"]["CustomerTier"] == {"Gold": ["gold", "值Gold"], "Basic": ["basic", "值Basic"]}
    assert on.check_documents(onto, mapping, evidence, MODEL, CATALOG) == []


def test_model_variant_drops_only_the_bad_relationship():
    bad = copy.deepcopy(TABLE_N)
    bad["entities"][1]["relationships"][2]["field"] = "Shop_Order.Total"
    chat = FakeChat(table=bad)
    out = build("model", chat)
    assert out["status"] == "accepted", out["errors"]
    assert "amount" not in {r["name"] for r in concepts_of(out)["Order"]["relationships"]}
    assert any("Order.amount" in e and "Shop_Order.Total" in e for e in out["rejected_answers"])
    assert len([c for c in chat.calls if c["task"] == "ontology-table"]) == 1   # no whole-reply retry


def test_model_variant_entity_without_valid_identity_is_dropped_with_its_links():
    bad = copy.deepcopy(TABLE_N)
    bad["entities"][0]["identify_by"] = ["id"]
    out = build("model", FakeChat(table=bad))
    assert out["status"] == "accepted", out["errors"]
    assert "Customer" not in concepts_of(out)
    assert "placed_by" not in {r["name"] for r in concepts_of(out)["Order"]["relationships"]}
    assert any(e.startswith("table: Customer") for e in out["rejected_answers"])


def test_unusable_reply_is_asked_again():
    out = build("model", FakeChat(table=["not json", TABLE_N]))
    assert out["status"] == "accepted" and out["stats"]["feedback_rounds"] == 1


# ---------------------------------------------------------------- variant S (skeleton first, small answers)

def test_skeleton_reads_the_model_by_rule():
    sk = on.skeleton(MODEL)
    assert set(sk) == {"ShopCustomer", "ShopOrder"}
    assert sk["ShopOrder"]["identify_by"] == ["orderid"]
    assert sk["ShopOrder"]["rels"]["amount"] == {"field": "Shop_Order.Amount", "type": "Decimal",
                                                "about": None}
    assert sk["ShopOrder"]["rels"]["shop_customer"]["entity"] == "ShopCustomer"
    assert sk["ShopOrder"]["rels"]["shop_customer"]["join"] == [["Shop_Order.CustomerID", "Shop_Customer.CustomerID"]]


def test_skeleton_variant_asks_one_small_question_per_entity_and_applies_the_answers():
    chat = FakeChat()
    out = build("skeleton", chat)
    assert out["status"] == "accepted", out["errors"]
    asked = {c["entity"]: c for c in chat.calls if c["task"] == "ontology-entity"}
    assert sorted(asked) == ["ShopCustomer", "ShopOrder"]
    assert "modifieddate" not in asked["ShopOrder"]["relationships"]   # technical fields are not even shown
    concepts = concepts_of(out)
    assert {r["name"] for r in concepts["Order"]["relationships"]} == {"nr", "placed_by", "amount"}
    assert concepts["Order"]["identify_by"] == ["nr"]
    children = children_of(out, "Order")
    assert children["placed_by"]["referent_mappings"] == [{"relationship": "nr", "expression": "Shop_Order.CustomerID"}]
    assert children["amount"] == {"concept": "Money", "expression": "Shop_Order.Amount"}
    assert concepts["Money"] == {"concept": "Money", "type": "ValueType", "extends": ["Decimal"]}
    assert out["rejected_answers"] == []


def test_one_bad_answer_keeps_the_rest_of_the_answer_and_the_ontology():
    answers = copy.deepcopy(ANSWERS)
    answers["ShopOrder"].update(identity=["nope"], kind="maybe", value_types={"amount": "Decimal"},
                                relationships={"orderid": "Bad Name", "shop_customer": "placed_by"})
    out = build("skeleton", FakeChat(entity=answers))
    assert out["status"] == "accepted", out["errors"]
    order = concepts_of(out)["Order"]   # the valid name is applied
    assert order["identify_by"] == ["orderid"]   # the rule identity stays
    assert {"orderid", "placed_by", "amount"} <= {r["name"] for r in order["relationships"]}
    rejected = " | ".join(out["rejected_answers"])
    assert "ShopOrder.identity" in rejected and "ShopOrder.kind" in rejected
    assert "ShopOrder.value_types.amount" in rejected and "ShopOrder.relationships.orderid" in rejected


def test_snapshot_identity_answer_removes_the_batch_and_keeps_the_business_date():
    snap = {"version": "0.2.0.dev0", "name": "snap", "metrics": [], "datasets": [
        {"name": "Cust", "primary_key": ["Batch", "AsOf", "CustomerID"],
         "description": "One customer per business snapshot.",
         "fields": [_field("Batch", "String", "Load batch hash.", AUDIT), _field("AsOf", "Date", "Snapshot date."),
                    _field("CustomerID", "String"), _field("Segment", "String")]},
        {"name": "Acct", "primary_key": ["Batch", "AsOf", "AccountNo"],
         "description": "One account per business snapshot.",
         "fields": [_field("Batch", "String", "Load batch hash.", AUDIT), _field("AsOf", "Date", "Snapshot date."),
                    _field("AccountNo", "String"), _field("CustomerID", "String")]}],
        "relationships": [{"name": "fk", "from": "Acct", "to": "Cust", "from_columns": ["Batch", "AsOf", "CustomerID"],
                           "to_columns": ["Batch", "AsOf", "CustomerID"]}]}
    assert set(on.skeleton(snap)) == {"Cust", "Acct"}
    rule_only = build("skeleton", FakeChat(entity={}), model=snap, catalog=[])
    assert rule_only["status"] == "accepted", rule_only["errors"]
    om = {m["concept"]: m for m in rule_only["model_mapping"]["concept_mappings"]}
    assert len(om["Acct"]["object_mappings"][0]["referent_mappings"]) == 3   # the declared key, as values
    answers = {"Cust": {"name": "Customer", "identity": ["customerid"]},
               "Acct": {"name": "Account", "identity": ["accountno"], "relationships": {"cust": "held_by"}}}
    out = build("skeleton", FakeChat(entity=answers), model=snap, catalog=[])
    assert out["status"] == "accepted", out["errors"]
    concepts = concepts_of(out)
    assert concepts["Customer"]["identify_by"] == ["customerid"]
    assert {r["name"] for r in concepts["Customer"]["relationships"]} == {"customerid", "asof", "segment"}
    assert children_of(out, "Account")["held_by"]["referent_mappings"] == [
        {"relationship": "customerid", "expression": "Acct.CustomerID"}]


def test_technical_answer_drops_the_table_and_its_links_hold_the_key_value():
    answers = copy.deepcopy(ANSWERS)
    answers["ShopCustomer"]["kind"] = "technical"
    out = build("skeleton", FakeChat(entity=answers), catalog=[c for c in CATALOG if c["id"] != "doc:buyer"])
    assert out["status"] == "accepted", out["errors"]
    assert "Customer" not in concepts_of(out)
    assert children_of(out, "Order")["placed_by"] == {"concept": "Integer", "expression": "Shop_Order.CustomerID"}


def test_a_table_the_catalog_links_to_is_never_technical():
    answers = copy.deepcopy(ANSWERS)
    answers["ShopOrder"]["kind"] = "technical"   # order_amount links to Shop_Order.Amount
    out = build("skeleton", FakeChat(entity=answers))
    assert out["status"] == "accepted", out["errors"]
    assert "Order" in concepts_of(out)
    assert any("ShopOrder.kind" in e for e in out["rejected_answers"])


def test_same_as_folds_only_over_a_join_of_the_whole_identity():
    model = copy.deepcopy(MODEL)
    model["datasets"].append({"name": "Shop_Profile", "primary_key": ["CustomerID"], "description": "Profile.",
                              "fields": [_field("CustomerID", "Integer"), _field("Email", "String")]})
    model["relationships"].append({"name": "fk2", "from": "Shop_Profile", "to": "Shop_Customer",
                                   "from_columns": ["CustomerID"], "to_columns": ["CustomerID"]})
    answers = copy.deepcopy(ANSWERS)
    answers["ShopProfile"] = {"same_as": "ShopCustomer"}
    answers["ShopOrder"]["same_as"] = "ShopCustomer"   # an order is not a customer: no join of its identity
    out = build("skeleton", FakeChat(entity=answers), model=model)
    assert out["status"] == "accepted", out["errors"]
    concepts = concepts_of(out)
    assert "ShopProfile" not in concepts and "Order" in concepts
    assert children_of(out, "Customer")["email"] == {"concept": "String", "expression": "Shop_Profile.Email"}
    assert any("ShopOrder.same_as" in e for e in out["rejected_answers"])


def test_provider_failure_on_one_entity_keeps_its_rule_form():
    answers = copy.deepcopy(ANSWERS)
    answers["ShopCustomer"] = ChatError("The provider returned HTTP 500.")
    out = build("skeleton", FakeChat(entity=answers))
    assert out["status"] == "accepted", out["errors"]
    assert "ShopCustomer" in concepts_of(out)
    assert any("ShopCustomer" in e and "HTTP 500" in e for e in out["rejected_answers"])


# ---------------------------------------------------------------- documents step

def test_obligations_are_not_modelled_and_listed_with_the_reason():
    docs = copy.deepcopy(DOCS)
    docs["entities"][0]["relationships"].append({"name": "delivery_duty", "value_type": "String",
                                                 "concept": "doc:delivery-duty"})
    chat = FakeChat(docs=docs)
    out = build("model", chat)
    assert out["status"] == "accepted", out["errors"]
    asked = [c["id"] for p in chat.calls if p["task"] == "ontology-documents" for c in p["catalog"]]
    assert "doc:delivery-duty" not in asked and "order_amount" not in asked   # code decides those
    assert "delivery_duty" not in {r["name"] for r in concepts_of(out)["Agreement"]["relationships"]}
    reasons = {r["concept"]: r["reason"] for r in out["evidence_mapping"]["not_modelled"]}
    assert "obligation" in reasons["doc:delivery-duty"] and "no value" in reasons["doc:delivery-duty"]
    assert not [p for p in chat.calls if p["task"] == "ontology-obligations"]   # no passage text: nothing to ask


def _obligation(cid, examples, unit=None):
    return {"id": cid, "label": cid.split(":")[-1].replace("-", " "), "type": "obligation", "unit": unit,
            "origin": "document", "status": "proposed", "definition": "A duty an agreement states.",
            "examples": examples, "links": [], "evidence": {"chunks": ["c9"], "catalog_version": "cat-1"}}


OBLIGATIONS = [_obligation("doc:pay-term", ["Invoices are payable within 30 days of the invoice date."]),
               _obligation("doc:notice", ["Either party may end it with ninety days of written notice."]),
               _obligation("doc:loss-cap", ["Losses will stay at or below 2 percent of units."], unit="percent"),
               _obligation("doc:keep-records", ["The seller must keep records of every delivery."])]


def test_obligation_with_a_stated_value_and_unit_is_modelled_on_the_entity_its_passages_concern():
    docs = copy.deepcopy(DOCS)
    docs["entities"][0]["relationships"] += [
        {"name": "payment_term", "value_type": "Integer", "concept": "doc:pay-term"},
        {"name": "notice_period", "value_type": "Integer", "concept": "doc:notice"},
        {"name": "loss_cap", "value_type": "Decimal", "concept": "doc:loss-cap"},
        {"name": "records", "value_type": "String", "concept": "doc:keep-records"}]
    chat = FakeChat(docs=docs, obligations={
        "doc:pay-term": {"kind": "value", "stated": "30 days"},
        "doc:notice": {"kind": "value", "stated": "ninety days"},
        "doc:loss-cap": {"kind": "threshold", "stated": None},
        "doc:keep-records": {"kind": "narrative", "stated": None}})
    out = build("skeleton", chat, catalog=CATALOG + OBLIGATIONS)
    assert out["status"] == "accepted", out["errors"]
    asked = [p for p in chat.calls if p["task"] == "ontology-obligations"]
    assert len(asked) == 1 and {c["id"] for c in asked[0]["concepts"]} == {o["id"] for o in OBLIGATIONS}
    shown = {c["id"]: c for p in chat.calls if p["task"] == "ontology-documents" for c in p["catalog"]}
    assert shown["doc:pay-term"]["stated"] == "30 days"   # the checked value goes to the placing step
    assert "doc:loss-cap" not in shown and "doc:keep-records" not in shown
    rows = {e["concept"]: e["relationship"] for e in out["evidence_mapping"]["evidence_mappings"]}
    assert rows["doc:pay-term"] == "Agreement.payment_term" and rows["doc:notice"] == "Agreement.notice_period"
    reasons = {r["concept"]: r["reason"] for r in out["evidence_mapping"]["not_modelled"]}
    assert reasons["doc:loss-cap"] == "a threshold on a measure is a query condition; not modelled in this step"
    assert "narrative" in reasons["doc:keep-records"] and "no value" in reasons["doc:keep-records"]
    assert "doc:pay-term" not in reasons and "doc:notice" not in reasons


def test_obligation_answer_that_does_not_copy_a_value_with_a_unit_is_dropped_and_listed():
    chat = FakeChat(obligations={
        "doc:pay-term": {"kind": "value", "stated": "45 days"},    # not in the passage
        "doc:notice": {"kind": "value", "stated": "ninety"},       # no unit
        "doc:loss-cap": {"kind": "maybe"},                         # not a kind
        "doc:keep-records": {"kind": "value", "stated": "every delivery"}})   # no number
    out = build("skeleton", chat, catalog=CATALOG + OBLIGATIONS)
    assert out["status"] == "accepted", out["errors"]
    reasons = {r["concept"]: r["reason"] for r in out["evidence_mapping"]["not_modelled"]}
    assert all(o["id"] in reasons for o in OBLIGATIONS)
    rejected = " | ".join(out["rejected_answers"])
    assert all(o["id"] in rejected for o in OBLIGATIONS)
    shown = [c["id"] for p in chat.calls if p["task"] == "ontology-documents" for c in p["catalog"]]
    assert not set(shown) & {o["id"] for o in OBLIGATIONS}


def test_party_attaches_to_the_table_entity_its_link_names_or_stays_document_only():
    docs = copy.deepcopy(DOCS)
    docs["entities"][0]["relationships"] += [
        {"name": "buyer", "value_type": "String", "concept": "doc:buyer"},
        {"name": "seller", "entity": "Customer", "concept": "doc:seller"}]
    out = build("model", FakeChat(docs=docs))
    assert out["status"] == "accepted", out["errors"]
    rels = {r["name"]: r["roles"][0]["concept"] for r in concepts_of(out)["Agreement"]["relationships"]}
    assert rels["buyer"] == "Customer"   # its catalog link names Shop_Customer.CustomerID
    assert rels["seller"] == "String"    # no link: document-only


def test_documents_are_asked_in_small_batches_that_share_their_entities(monkeypatch):
    monkeypatch.setattr(on, "DOC_BATCH", 1)
    second = {"value_types": [], "entities": [{"name": "Agreement", "identify_by": ["document"], "relationships": [
        {"name": "buyer", "value_type": "String", "concept": "doc:buyer"}]}], "attach": [], "rules": []}
    chat = FakeChat(docs=[DOCS, second, {"entities": []}])
    out = build("model", chat)
    assert out["status"] == "accepted", out["errors"]
    batches = [c for c in chat.calls if c["task"] == "ontology-documents"]
    assert len(batches) == 3 and all(len(b["catalog"]) == 1 for b in batches)
    assert batches[1]["document_entities"][0]["entity"] == "Agreement"
    assert {"warranty_period", "buyer"} <= {r["name"] for r in concepts_of(out)["Agreement"]["relationships"]}


def test_rule_with_an_invented_threshold_is_dropped_and_listed():
    docs = copy.deepcopy(DOCS)
    docs["rules"][0]["expression"] = "Order.amount > 1000"
    out = build("model", FakeChat(docs=docs))
    assert out["status"] == "accepted", out["errors"]
    assert "LargeOrder" not in concepts_of(out)
    assert any("1000" in e for e in out["rejected_answers"])


def test_unknown_synonym_key_is_dropped_and_listed():
    def syn(payload):
        out = synonyms_for(payload["elements"])
        out["relationship_synonyms"]["Order.colour"] = ["colour", "颜色"]
        return out
    out = build("model", FakeChat(syn=syn))
    assert out["status"] == "accepted", out["errors"]
    assert "Order.colour" not in out["ontology"]["ai_context"]["relationship_synonyms"]
    assert any("Order.colour" in e for e in out["rejected_answers"])


def test_evidence_concept_must_exist_in_the_catalog():
    docs = copy.deepcopy(DOCS)
    docs["entities"][0]["relationships"][2]["concept"] = "doc:invented"
    out = build("model", FakeChat(docs=docs))
    assert out["status"] == "accepted", out["errors"]
    assert "warranty_period" not in {r["name"] for r in concepts_of(out)["Agreement"]["relationships"]}
    assert any("doc:invented" in e for e in out["rejected_answers"])


def test_document_checks_follow_the_official_schema_rules():
    out = build("model", FakeChat())
    onto = copy.deepcopy(out["ontology"])
    order = next(c for c in onto["ontology"] if c["concept"] == "Order")
    order["relationships"][1]["multiplicity"] = "ManyToMany"
    order["identify_by"] = ["number"]
    mapping = copy.deepcopy(out["model_mapping"])
    mapping["concept_mappings"][0]["object_mappings"][0]["referent_mappings"][0]["expression"] = "Shop_Customer.Nope"
    errors = on.check_documents(onto, mapping, out["evidence_mapping"], MODEL, CATALOG)
    assert any("ManyToMany" in e for e in errors)
    assert any("identify_by number" in e for e in errors)
    assert any("Shop_Customer.Nope" in e for e in errors)


def test_export_writes_three_yaml_documents(tmp_path):
    out = build("model", FakeChat())
    paths = on.export(out, tmp_path, "shop")
    assert sorted(p.name for p in paths) == ["shop_evidence.mapping.yaml", "shop_model.mapping.yaml",
                                             "shop_ontology.yaml"]
    onto = yaml.safe_load((tmp_path / "shop_ontology.yaml").read_text(encoding="utf-8"))
    assert onto["version"] == "0.2.0.dev0" and onto["name"] == "shop_ontology"
    mapping = yaml.safe_load((tmp_path / "shop_model.mapping.yaml").read_text(encoding="utf-8"))
    assert mapping["ontology_ref"] == {"name": "shop_ontology", "iri": "shop_ontology.yaml"}
    assert mapping["semantic_model_ref"]["name"] == "shop_demo"


def test_export_refuses_a_rejected_output(tmp_path):
    with pytest.raises(ValueError):
        on.export({"status": "rejected", "errors": ["x"]}, tmp_path, "shop")


def test_skeleton_of_the_real_models_needs_no_network():
    for path in ("demo_data/manufacturing/semantics/manufacturing.ossie.yaml", "demo_data/finance/finance.ossie.yaml"):
        model = yaml.safe_load((ROOT / path).read_text())
        sk = on.skeleton(model)
        assert len(sk) >= 10 and all(c["rels"] for c in sk.values())
        out = on.build_ontology("x", model, [], FakeChat(entity={}, docs={"entities": []}), "skeleton")
        assert out["status"] == "accepted", out["errors"][:5]   # the rule form alone passes every code check


def test_stage_never_reads_the_reference_ontologies():
    source = (ROOT / "semantic_pipeline_v2" / "ontology.py").read_text()
    assert "_ontology.yaml" not in source.replace('f"{dataset}_ontology.yaml"', "")
    assert "check_reference" not in source and "coverage.md" not in source


# ---------------------------------------------------------------- T3.4b provider diagnostic

def test_decision_chat_names_the_finish_reason_and_reply_length():
    from io import BytesIO
    from semantic_pipeline_v2 import concept_catalog as cc

    class Opener:
        def open(self, request, timeout):
            body = {"choices": [{"finish_reason": "length", "message": {"content": "x" * 123}}]}
            return BytesIO(json.dumps(body).encode())

    chat = cc.DecisionChat("k", cc.DECISION_MODEL, opener=Opener())
    with pytest.raises(ChatError) as error:
        chat.complete("s", "u")
    assert "length" in str(error.value) and "123" in str(error.value)


def test_an_unchanged_or_empty_rename_is_no_rejection_and_value_types_accept_the_new_name():
    answers = copy.deepcopy(ANSWERS)
    answers["ShopOrder"]["relationships"] = {"orderid": "nr", "amount": "amount", "shop_customer": None}
    answers["ShopOrder"]["value_types"] = {"nr": "OrderNumber", "amount": "Money"}   # keyed by the new name
    out = build("skeleton", FakeChat(entity=answers))
    assert out["status"] == "accepted", out["errors"]
    assert out["rejected_answers"] == []
    assert children_of(out, "Order")["amount"]["concept"] == "Money"


def test_model_variant_bad_verbalizes_falls_back_to_the_code_sentence():
    bad = copy.deepcopy(TABLE_N)
    bad["entities"][1]["relationships"][2]["verbalizes"] = "{Order} has {order_amount}"
    out = build("model", FakeChat(table=bad))
    assert out["status"] == "accepted", out["errors"]
    amount = next(r for r in concepts_of(out)["Order"]["relationships"] if r["name"] == "amount")
    assert amount["verbalizes"] == ["{Order} has amount {Money}"]
    assert any("Order.amount" in e and "verbalizes" in e for e in out["rejected_answers"])
