"""Round 3: one Ossie foundation for both pipelines (plan docs/plans/2026-11-26-v2-ontology-foundation.md), OF-1 to OF-16.

The foundation is a given input (the ontology and model mapping of a pack). Here a small synthetic foundation over
fields of the manufacturing model is written to a temporary folder; its entity and relationship names are made up and
need not match the pack's files. Tables are made-up CSV rows; model replies are scripted test doubles.
"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

from test_key_match import keys, tables
from test_link_groups import FakeMapper, M, Recorder, lk, reply
from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import load_workspace

ROOT = Path(__file__).resolve().parents[1]
ON = {"V2_FOUNDATION": "1"}
ROUND2 = ("V2_RECORD_KEYS", "V2_AMENDMENTS", "V2_PROSE_PASS", "V2_DOC_CONCEPTS", "V2_LINK_ROUND2", "V2_LINK_GROUPS",
          "V2_KEY_MATCH", "V2_LINK_VERIFY", "V2_DOC_CONTEXT", "V2_FOUNDATION")
H, D = M + "Sales_SalesOrderHeader/", M + "Sales_SalesOrderDetail/"
SUB, TAX, FREIGHT, TOTAL, DUE = (H + n for n in ("SubTotal", "TaxAmt", "Freight", "TotalDue", "DueDate"))
SALES_PRICE, BUY_PRICE = D + "UnitPrice", M + "Purchasing_PurchaseOrderDetail/UnitPrice"
DATA = {"Sales_SalesOrderHeader": {"SalesOrderID": ["71774", "61210"], "SalesOrderNumber": ["SO71774", "SO61210"],
                                   "CustomerID": ["29847", "29783"]},
        "Sales_Customer": {"CustomerID": ["29847", "29783"], "AccountNumber": ["AW00029847", "AW00029783"]},
        "Purchasing_PurchaseOrderHeader": {"PurchaseOrderID": ["418", "419"], "VendorID": ["1498", "1498"]},
        "Purchasing_Vendor": {"BusinessEntityID": ["1498"], "AccountNumber": ["TRIKES0001"]}}


def rel(name, target, multiplicity="ManyToOne", **extra):
    return {"name": name, "roles": [{"concept": target}], "multiplicity": multiplicity,
            "verbalizes": [f"{{X}} has {name} {{{target}}}".replace("{X}", "{" + extra.pop("owner", "X") + "}")], **extra}


def entity(name, identify, rels, description="A thing."):
    for r in rels:
        r["verbalizes"] = [v.replace("{X}", "{" + name + "}") for v in r["verbalizes"]]
    return {"concept": name, "type": "EntityType", "description": description, "identify_by": identify,
            "relationships": rels}


def mapping(concept, ident, children):
    om = {"referent_mappings": [{"relationship": r, "expression": e} for r, e in ident]}
    kids = [{"relationship": r, "object_mapping": ({"concept": t, "expression": e} if isinstance(e, str) else
                                                   {"concept": t, "referent_mappings": [{"relationship": e[0], "expression": e[1]}]})}
            for r, t, e in children]
    return {"concept": concept, "object_mappings": [om], "link_mappings": [{"object_mapping": om, "children": kids}]}


def write_foundation(folder, extra_sales=(), extra_children=()):
    """A synthetic foundation: a sales order with its customer and lines, a purchase order with its lines, a product."""
    onto = {"version": "0.2.0.dev0", "name": "manufacturing_ontology", "ai_context": {"concept_synonyms": {
        "SalesOrder": ["sales order", "销售订单"], "PurchaseOrder": ["purchase order", "采购订单"]}}, "ontology": [
        {"concept": "Amount", "type": "ValueType", "extends": ["Decimal"]},
        entity("SalesOrder", ["nr"], [rel("nr", "Integer", "OneToOne"), rel("number", "String", "OneToOne"),
                                      rel("placed_by", "Customer"), rel("subtotal", "Amount"), rel("tax", "Amount"),
                                      rel("freight", "Amount"),
                                      rel("total_due", "Amount",
                                          derived_by=["Amount == SalesOrder.subtotal + SalesOrder.tax + SalesOrder.freight"]),
                                      rel("due_date", "Date"), *extra_sales]),
        entity("Customer", ["nr"], [rel("nr", "Integer", "OneToOne"), rel("account_number", "String", "OneToOne")]),
        entity("SalesOrderLine", ["nr"], [rel("nr", "Integer", "OneToOne"), rel("in_order", "SalesOrder"),
                                          rel("of_product", "Product"), rel("unit_price", "Amount")]),
        entity("Product", ["nr"], [rel("nr", "Integer", "OneToOne"), rel("name", "String")]),
        entity("PurchaseOrder", ["nr"], [rel("nr", "Integer", "OneToOne"), rel("total_due", "Amount")]),
        entity("PurchaseOrderLine", ["nr"], [rel("nr", "Integer", "OneToOne"), rel("in_order", "PurchaseOrder"),
                                             rel("unit_price", "Amount")]),
        entity("Agreement", ["document"], [rel("document", "String", "OneToOne"), rel("warranty_period", "Integer")]),
    ]}
    s, d, p = "Sales_SalesOrderHeader.", "Sales_SalesOrderDetail.", "Purchasing_PurchaseOrderDetail."
    maps = {"version": "0.2.0.dev0", "name": "manufacturing_model_mapping",
            "ontology_ref": {"name": "manufacturing_ontology", "iri": "manufacturing_ontology.yaml"},
            "semantic_model_ref": {"name": "adventureworks_manufacturing_demo"}, "concept_mappings": [
                mapping("SalesOrder", [("nr", s + "SalesOrderID")], [
                    ("number", "String", s + "SalesOrderNumber"), ("placed_by", "Customer", ("nr", s + "CustomerID")),
                    ("subtotal", "Amount", s + "SubTotal"), ("tax", "Amount", s + "TaxAmt"),
                    ("freight", "Amount", s + "Freight"), ("total_due", "Amount", s + "TotalDue"),
                    ("due_date", "Date", f"CAST({s}DueDate AS DATE)"), *extra_children]),
                mapping("Customer", [("nr", "Sales_Customer.CustomerID")],
                        [("account_number", "String", "Sales_Customer.AccountNumber")]),
                mapping("SalesOrderLine", [("nr", d + "SalesOrderDetailID")], [
                    ("in_order", "SalesOrder", ("nr", d + "SalesOrderID")),
                    ("of_product", "Product", ("nr", d + "ProductID")), ("unit_price", "Amount", d + "UnitPrice")]),
                mapping("Product", [("nr", "Production_Product.ProductID")],
                        [("name", "String", "Production_Product.Name")]),
                mapping("PurchaseOrder", [("nr", "Purchasing_PurchaseOrderHeader.PurchaseOrderID")],
                        [("total_due", "Amount", "Purchasing_PurchaseOrderHeader.TotalDue")]),
                mapping("PurchaseOrderLine", [("nr", p + "PurchaseOrderDetailID")], [
                    ("in_order", "PurchaseOrder", ("nr", p + "PurchaseOrderID")), ("unit_price", "Amount", p + "UnitPrice")]),
            ]}
    folder.mkdir(parents=True, exist_ok=True)
    onto_path, map_path = fd.files("manufacturing", folder)
    onto_path.write_text(yaml.safe_dump(onto, sort_keys=False, allow_unicode=True))
    map_path.write_text(yaml.safe_dump(maps, sort_keys=False, allow_unicode=True))
    return fd.load("manufacturing", folder, environ=ON)


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in ROUND2:
        monkeypatch.delenv(name, raising=False)


def run(ws, folder, texts, ids, decide, foundation=None, title="Document"):
    texts = [texts] if isinstance(texts, str) else texts
    rows = [{"chunk_id": f"c{n}", "source_id": "src:doc", "source_revision": "a" * 64, "start_offset": n * 100,
             "end_offset": n * 100 + len(t), "page": 0, "text": t, "speaker": None} for n, t in enumerate(texts)]
    chat = Recorder(decide)
    links = build_links(ws, rows, FakeMapper(ws, ids), Interpreter(chat), EntityKeys(ws, folder), title=title,
                        source_kind="document", foundation=foundation)
    return links, chat


def offered(chat):
    """The definition ids each shortlist or deciding call offered."""
    out = []
    for _, u in chat.calls:
        data = json.loads(u)
        for key in ("definitions", "candidates"):
            if key in data:
                out.append([d["id"] for d in data[key]])
    return out


def says_each(*pairs):
    return lambda d: reply(*[lk(i, v, "USD") for i, v in pairs if v in d["passage"]][:3])


# ---------------------------------------------------------------- OF-1: the given files, the tool on both models

CHECKOUT = Path.home() / "v2-work-durable/ossie-official"
OSSIE_PY = Path.home() / "v2-work-durable/venv-ossie/bin/python"


@pytest.mark.skipif(not (CHECKOUT / "validation/validate.py").is_file() or not OSSIE_PY.is_file(),
                    reason="needs the official Apache Ossie checkout and its venv (opt-in)")
@pytest.mark.parametrize("dataset", ["manufacturing", "finance"])
def test_of1_the_given_foundation_passes_the_official_validator(dataset):
    for path, schema in zip(fd.files(dataset), ("ontology/ontology.json", "ontology/mapping.json")):
        run_ = subprocess.run([str(OSSIE_PY), str(CHECKOUT / "validation/validate.py"), str(path), "--schema",
                               str(CHECKOUT / schema)], capture_output=True, text=True)
        assert run_.returncode == 0 and "PASSED" in run_.stdout, run_.stdout + run_.stderr


@pytest.mark.parametrize("dataset", ["manufacturing", "finance"])
def test_of1_the_tool_runs_on_both_models_and_every_mapped_entity_has_identify_by(dataset):
    model = yaml.safe_load((ROOT / fd.MODELS[dataset]).read_text())
    given = fd.Foundation(*(yaml.safe_load(p.read_text()) for p in fd.files(dataset)))
    data = ROOT / fd.DATA[dataset]
    if not data.is_dir():
        pytest.skip(f"no local data for {dataset}")
    found = fd.check(dataset, model, given, data)
    onto, maps = fd.proposals(dataset, model, given, found)
    assert found["entities"] and all(given.entities[e]["identify_by"] for e in given.bound)
    merged, _ = fd.merge(given.ontology, given.mapping, onto, maps)
    assert {c["concept"] for c in given.ontology["ontology"]} <= {c["concept"] for c in merged["ontology"]}


# ---------------------------------------------------------------- OF-2, OF-3: the tool's proposals

def test_of2_a_number_column_with_one_prefix_and_digits_gets_a_pattern_and_an_unstable_one_none():
    assert fd.number_pattern([f"SO{n}" for n in range(43659, 43700)]) == "SO[0-9]{5}"
    assert fd.number_pattern([f"PO{10 ** 7 + n}" for n in range(9)] + ["PO123456789", "PO12345678901"]) == "PO[0-9]{8,11}"
    assert fd.number_pattern([f"SO{n}" for n in range(43659, 43700)] + ["SX43701"]) is None        # two prefixes
    assert fd.number_pattern([f"BK-M{n}S-42" for n in range(20)]) is None                           # not prefix plus digits
    assert fd.number_pattern(["SO43659"] * 20) is None                                              # repeated values


def test_of3_a_sum_that_holds_on_every_row_is_proposed_and_one_that_fails_on_one_row_is_not():
    rows = [{"Sub": f"{100 + n}.50", "Tax": f"{n}.25", "Freight": "2.00", "Total": f"{102 + 2 * n}.75", "Qty": "3"}
            for n in range(12)]
    units = {"Sub": "money", "Tax": "money", "Freight": "money", "Total": "money", "Qty": "units"}
    assert ("Total", ("Sub", "Tax", "Freight"), "+", 12) in fd.amount_rules(rows, units)
    rows[5] = {**rows[5], "Total": "999.00"}
    assert not any(r[0] == "Total" for r in fd.amount_rules(rows, units))
    assert not any("Qty" in r[1] for r in fd.amount_rules(rows, units))                  # a sum adds one unit only


def test_of3_the_tool_proposes_the_missing_fields_and_the_rule_on_the_model(tmp_path):
    model = yaml.safe_load((ROOT / fd.MODELS["manufacturing"]).read_text())
    given = write_foundation(tmp_path / "f")
    rows = {"SalesOrderID": [str(n) for n in range(12)], "SubTotal": [f"{100 + n}.50" for n in range(12)],
            "TaxAmt": [f"{n}.25" for n in range(12)], "Freight": ["2.00"] * 12,
            "TotalDue": [f"{102 + 2 * n}.75" for n in range(12)], "SalesOrderNumber": [f"SO{43659 + n}" for n in range(12)]}
    found = fd.check("manufacturing", model, given, tables(tmp_path, {"Sales_SalesOrderHeader": rows}))
    [rule] = [r for r in found["rules"] if r["entity"] == "SalesOrder"]
    assert (rule["result"], set(rule["terms"]), rule["declared"]) == ("TotalDue", {"SubTotal", "TaxAmt", "Freight"}, True)
    assert {"entity": "SalesOrder", "table": "Sales_SalesOrderHeader", "field": "SalesOrderNumber",
            "pattern": "SO[0-9]{5}", "relationship": "number", "rows": 12} in found["patterns"]
    [sales] = [e for e in found["entities"] if e["entity"] == "SalesOrder"]
    assert "ShipDate" in {m["field"] for m in sales["missing"]} and "rowguid" not in {m["field"] for m in sales["missing"]}


# ---------------------------------------------------------------- OF-4: switch and files

def test_of4_without_the_switch_or_without_the_files_there_is_no_foundation(tmp_path):
    write_foundation(tmp_path / "f")
    assert fd.load("manufacturing", tmp_path / "f", environ={}) is None
    assert fd.load("manufacturing", tmp_path / "empty", environ=ON) is None
    assert fd.load("manufacturing", tmp_path / "f", environ=ON) is not None


def test_of4_with_the_switch_on_and_no_files_pipeline_a_runs_as_round_2(off, mfg, tmp_path, monkeypatch):
    texts = ["Sales order: SO71774", "The unit price is 356.898 USD."]
    decide = lambda d: reply(*[lk(i, "356.898", "USD") for i in (SALES_PRICE, BUY_PRICE)  # noqa: E731
                               if any(c["id"] == i for c in d["candidates"])])
    plain, chat_plain = run(mfg, tables(tmp_path, DATA), texts, [BUY_PRICE, SALES_PRICE], decide)
    monkeypatch.setenv("V2_FOUNDATION", "1")
    monkeypatch.setattr(fd, "PACKS", {"manufacturing": str(tmp_path / "no-pack")})
    from semantic_pipeline_v2 import evidence_links as el
    got, chat_got = run(mfg, tables(tmp_path, DATA), texts, [BUY_PRICE, SALES_PRICE], decide, foundation=el._GIVEN)
    assert got == plain and sorted(chat_got.calls) == sorted(chat_plain.calls)


# ---------------------------------------------------------------- OF-5 to OF-7: entity first

def decide_prices(d):
    return reply(*[lk(i, "356.898", "USD") for i in (SALES_PRICE, BUY_PRICE)
                   if any(c["id"] == i for c in d["candidates"]) and "356.898" in d["passage"]])


def test_of5_a_sales_document_is_offered_only_the_sales_order_and_its_neighbours(off, mfg, tmp_path):
    f = write_foundation(tmp_path / "f")
    texts = ["Sales order: SO71774", "The unit price is 356.898 USD."]
    plain, chat = run(mfg, tables(tmp_path, DATA), texts, [BUY_PRICE, SALES_PRICE], decide_prices)
    assert {k["definition_id"] for k in plain if k["definition_id"]} == {BUY_PRICE, SALES_PRICE}   # off: as round 2
    got, chat = run(mfg, tables(tmp_path, DATA), texts, [BUY_PRICE, SALES_PRICE], decide_prices, foundation=f)
    assert {k["definition_id"] for k in got if k["definition_id"]} == {SALES_PRICE}
    allowed = {f"{M}{x.replace('.', '/')}" for x in f.offered_fields("SalesOrder")}
    assert all(set(ids) <= allowed and BUY_PRICE not in ids for ids in offered(chat))
    assert {SUB, SALES_PRICE, M + "Sales_Customer/AccountNumber", M + "Production_Product/Name"} <= allowed
    assert got[-1]["notes"]["foundation"]["entity"] == "SalesOrder"


def test_of5_the_entity_is_the_record_the_others_hang_on_and_a_tie_goes_to_the_title_then_the_model(mfg, tmp_path):
    f = write_foundation(tmp_path / "f")
    model, ek = yaml.safe_load((ROOT / fd.MODELS["manufacturing"]).read_text()), EntityKeys(mfg, tables(tmp_path, DATA))
    assert fd.document_entity(f, model, ek, "Customer AW00029847, sales order SO71774.", "Confirmation")[0] == "SalesOrder"
    assert fd.document_entity(f, model, ek, "采购订单号：PO418", "采购订单")[0] == "PurchaseOrder"
    assert fd.document_entity(f, model, ek, "No record at all.", "Purchase order")[0] == "PurchaseOrder"   # title only
    both = "Sales order SO71774 and purchase order PO418."
    assert fd.document_entity(f, model, ek, both, "Letter")[0] is None                                    # unsure
    assert fd.document_entity(f, model, ek, both, "Sales order")[0] == "SalesOrder"
    asked = []
    ask = lambda s, u: (asked.append(json.loads(u)), json.dumps({"entity": "PurchaseOrder"}))[1]  # noqa: E731
    assert fd.document_entity(f, model, ek, both, "Letter", ask=ask)[0] == "PurchaseOrder"
    assert asked[0]["entity_types"] == ["PurchaseOrder", "SalesOrder"]
    off_list = lambda s, u: json.dumps({"entity": "Invented"})  # noqa: E731
    assert fd.document_entity(f, model, ek, both, "Letter", ask=off_list)[0] is None


def test_of6_a_document_with_no_key_and_no_named_entity_runs_as_round_2(off, mfg, tmp_path):
    f = write_foundation(tmp_path / "f")
    texts = ["Minutes of the meeting.", "The unit price is 356.898 USD."]
    plain, chat_plain = run(mfg, tables(tmp_path, DATA), texts, [BUY_PRICE, SALES_PRICE], decide_prices, title="Minutes")
    got, chat_got = run(mfg, tables(tmp_path, DATA), texts, [BUY_PRICE, SALES_PRICE], decide_prices, foundation=f,
                        title="Minutes")
    assert got == plain and sorted(chat_got.calls) == sorted(chat_plain.calls)


def test_of7_a_form_of_one_entity_is_offered_every_relationship_of_that_entity(off, mfg, tmp_path):
    model = yaml.safe_load((ROOT / fd.MODELS["manufacturing"]).read_text())
    header = next(d for d in model["datasets"] if d["name"] == "Sales_SalesOrderHeader")
    taken = {"SalesOrderID", "SalesOrderNumber", "CustomerID", "SubTotal", "TaxAmt", "Freight", "TotalDue", "DueDate"}
    more = [x["name"] for x in header["fields"] if x["name"] not in taken]
    f = write_foundation(tmp_path / "f", [{"name": n.lower(), "roles": [{"concept": "String"}], "multiplicity": "ManyToOne",
                                           "verbalizes": ["{X} has {String}"]} for n in more],
                         [(n.lower(), "String", f"Sales_SalesOrderHeader.{n}") for n in more])
    texts = ["Sales order: SO71774"] + [f"Field {n}: value {n}" for n in range(30)]
    _, chat = run(mfg, tables(tmp_path, DATA), texts, [], lambda d: reply(), foundation=f)
    seen = {i for ids in offered(chat) for i in ids}
    own = {f"{M}{x.replace('.', '/')}" for rn, fs in f.bound["SalesOrder"]["rels"].items() for x in fs}
    assert len(own) >= 25 and own <= seen


# ---------------------------------------------------------------- OF-8 to OF-10: declared guards

@pytest.mark.parametrize("header, key", [("Sales order SO-71774", "Sales_SalesOrderHeader.SalesOrderID=71774"),
                                         ("销售订单号：SO71774", "Sales_SalesOrderHeader.SalesOrderID=71774"),
                                         ("原采购订单号：PO418", "Purchasing_PurchaseOrderHeader.PurchaseOrderID=418")])
def test_of8_a_document_number_in_the_header_gives_the_record_key_from_identify_by(off, mfg, tmp_path, header, key):
    f = write_foundation(tmp_path / "f")
    table = key.split(".", 1)[0]
    freight = M + table + "/TotalDue"   # a relationship both synthetic orders declare
    texts = [header, "The total due is 22.0087 USD."]
    decide = lambda d: reply(lk(freight, "22.0087", "USD")) if "22.0087" in d["passage"] else reply()  # noqa: E731
    plain, _ = run(mfg, tables(tmp_path, DATA), texts, [freight], decide)
    [p] = [k for k in plain if k["definition_id"]]
    assert not any(k.startswith(table) for k in keys(p))                                   # off: no key (round 2 off)
    got, _ = run(mfg, tables(tmp_path, DATA), texts, [freight], decide, foundation=f)
    [g] = [k for k in got if k["definition_id"]]
    assert key in keys(g)


AMOUNTS = ["Sales order: SO71774", "Subtotal 100.00 USD, tax 8.00 USD.", "Freight 2.00 USD, total due {total} USD."]
PAIRS = ((SUB, "100.00"), (TAX, "8.00"), (FREIGHT, "2.00"))


@pytest.mark.parametrize("total, holds", [("110.00", True), ("111.00", False)])
def test_of9_amounts_are_checked_with_the_rule_and_a_value_that_breaks_it_is_flagged(off, mfg, tmp_path, total, holds):
    f = write_foundation(tmp_path / "f")
    texts = [t.format(total=total) for t in AMOUNTS]
    decide = says_each(*PAIRS, (TOTAL, total))
    plain, _ = run(mfg, tables(tmp_path, DATA), texts, [SUB, TAX, FREIGHT, TOTAL], decide)
    assert {k["definition_id"]: k["relation"] for k in plain if k["definition_id"]}[TOTAL] == "states_value_of"
    got, _ = run(mfg, tables(tmp_path, DATA), texts, [SUB, TAX, FREIGHT, TOTAL], decide, foundation=f)
    links = {k["definition_id"]: k for k in got if k["definition_id"]}
    assert {i: links[i]["stated_value"] for i, _ in PAIRS} == dict(PAIRS)                 # each on its own relationship
    if holds:
        assert links[TOTAL]["stated_value"] == total and "flag" not in links[TOTAL]["notes"]
    else:
        assert links[TOTAL]["relation"] == "is_about" and links[TOTAL]["stated_value"] is None
        assert links[TOTAL]["notes"]["ruleCheck"]["stated"] == total and links[TOTAL]["notes"]["ruleCheck"]["computed"] == "110.00"
        assert links[TOTAL]["notes"]["flag"][-1]["rule"] == "foundation_rule"


@pytest.mark.parametrize("later, paired", [("The due date is changed to 2024-06-17.", True),
                                           ("The due date is 2024-06-17.", False)])
def test_of10_two_values_of_one_single_valued_relationship_of_one_record(off, mfg, tmp_path, later, paired):
    f = write_foundation(tmp_path / "f")
    texts = ["Sales order: SO71774", "The due date is 2024-06-10.", later]
    decide = says_each((DUE, "2024-06-10"), (DUE, "2024-06-17"))
    plain, _ = run(mfg, tables(tmp_path, DATA), texts, [DUE], decide)
    assert {(k["stated_value"], k.get("record_role")) for k in plain if k["definition_id"]} == {
        ("2024-06-10", None), ("2024-06-17", None)}                                          # off: two values in force
    got, _ = run(mfg, tables(tmp_path, DATA), texts, [DUE], decide, foundation=f)
    due = [k for k in got if k["definition_id"] == DUE]
    if paired:
        assert {(k["stated_value"], k.get("record_role")) for k in due} == {("2024-06-10", "earlier"), ("2024-06-17", None)}
    else:   # no change is written: never decided silently, the later value is flagged for review
        assert all(k.get("record_role") is None for k in due)
        assert due[-1]["notes"]["flag"][-1]["rule"] == "two_values_one_record"


# ---------------------------------------------------------------- OF-11, OF-12: Pipeline B

def test_of11_one_relationship_read_from_two_tables_is_one_concept(tmp_path):
    from semantic_pipeline_v2 import concept_catalog as cc
    f = write_foundation(tmp_path / "f")
    f.field_relationship["T2.Total"] = f.field_relationship["Sales_SalesOrderHeader.TotalDue"]   # a second table reads it
    card = lambda table, name: {"id": f"m:definition:x/field/{table}/{name}", "kind": "field", "name": name,  # noqa: E731
                                "label": "Total", "description": "The total amount due of one order, with tax.",
                                "concept": None, "role": "measure", "unit": None, "synonyms": [], "dataset": table}
    cards = {c["id"]: c for c in (card("Sales_SalesOrderHeader", "TotalDue"), card("T2", "Total"))}
    records = [{"chunk_id": f"c{n}", "source_id": "s1", "definition_id": i, "canonical_definition_id": i,
                "relation": "states_value_of", "stated_value": "5", "unit": None, "status": "proposed", "entity_keys": []}
               for n, i in enumerate(list(cards) * 2)]
    order = {f"c{n}": n for n in range(4)}
    assert len(cc.anchor_concepts(records, cards, [], order)) == 2                              # off: one per column
    [one] = cc.anchor_concepts(records, cards, [], order, foundation=f)
    assert {k["definition_id"] for k in one["links"]} == set(cards) and len(one["evidence"]) == 4


def test_of12_the_ontology_stage_takes_its_table_side_from_the_foundation_and_keeps_a_document_term(tmp_path):
    from test_ontology_stage import FakeChat
    from semantic_pipeline_v2 import ontology as on
    f = write_foundation(tmp_path / "f")
    model = yaml.safe_load((ROOT / fd.MODELS["manufacturing"]).read_text())
    term = {"id": "doc:warranty-duration", "label": "warranty duration", "type": "measure", "unit": "months",
            "origin": "document", "status": "corrected", "definition": "Months of warranty an agreement grants.",
            "synonyms": [], "examples": ["warranty of 24 months"], "links": [],
            "evidence": {"chunks": ["c7"], "catalog_version": "cat-1"}}
    docs = {"entities": [{"name": "Agreement", "identify_by": ["document"], "relationships": [
        {"name": "warranty_period", "value_type": "Integer", "concept": "doc:warranty-duration"}]}]}
    chat = FakeChat(entity={}, docs=docs)
    out = on.build_ontology("manufacturing", model, [term], chat, "skeleton", foundation=f)
    assert out["status"] == "accepted", out["errors"]
    assert not any(c["task"] == "ontology-entity" for c in chat.calls)                       # nothing asked about tables
    assert out["model_mapping"] == f.mapping
    concepts = {c["concept"]: c for c in out["ontology"]["ontology"]}
    assert {r["name"] for r in concepts["SalesOrder"]["relationships"]} == set(f.entities["SalesOrder"]["rels"])
    [row] = out["evidence_mapping"]["evidence_mappings"]
    assert (row["relationship"], row["value_type"], row["unit"], row["passages"]) == (
        "Agreement.warranty_period", "Integer", "months", ["c7"])


# ---------------------------------------------------------------- OF-16: the model is an input

def test_of16_the_model_and_the_given_files_are_byte_identical_after_the_tool_and_the_stage(tmp_path):
    paths = [ROOT / fd.MODELS["manufacturing"], *fd.files("manufacturing")]
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    out = tmp_path / "out"
    fd.main(["--dataset", "manufacturing", "--out", str(out), "--data", str(tables(tmp_path, DATA))])
    assert (out / "foundation_gaps_manufacturing.md").is_file()
    assert (out / "foundation_additions_manufacturing.proposed.yaml").is_file()
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths] == before
