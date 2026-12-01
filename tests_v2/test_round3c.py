"""Round 3c (27 November 2026): record keys on forms (F9) and amendments (F10), cases OF-30 to OF-32 of
docs/plans/2026-11-26-v2-ontology-foundation.md section 12.

Made-up forms and tables; model replies are scripted test doubles. C1 and C2 sit behind V2_FOUNDATION, C3 behind
V2_FORM_FIELDS, C4 behind V2_AMENDMENTS; each test also checks the switch off.
"""
import json

import pytest
import yaml

from test_key_match import tables
from test_link_groups import M, lk, reply
from test_ontology_foundation import DATA, ON, entity, mapping, rel, write_foundation
from test_round3b_forms import SWITCHES, cut, one_each, run, table_keys
from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace

P, V = M + "Purchasing_PurchaseOrderDetail/", M + "Purchasing_Vendor/"
TABLES = {**DATA, "Purchasing_Vendor": {"BusinessEntityID": ["1498"], "AccountNumber": ["TRIKES0001"],
                                         "Name": ["Northwind Cycles"]}}


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


def with_words(folder, **words):
    """The synthetic foundation with more entity words in its ai_context."""
    f = write_foundation(folder)
    onto_path, _ = fd.files("manufacturing", folder)
    onto = yaml.safe_load(onto_path.read_text())
    for entity, terms in words.items():
        onto["ai_context"]["concept_synonyms"][entity] += terms
    onto_path.write_text(yaml.safe_dump(onto, sort_keys=False, allow_unicode=True))
    return fd.load("manufacturing", folder, environ=ON) if words else f


def with_vendor(folder):
    """The synthetic foundation with a vendor that a purchase order is placed with, and a line's received quantity."""
    write_foundation(folder)
    onto_path, map_path = fd.files("manufacturing", folder)
    onto, maps = yaml.safe_load(onto_path.read_text()), yaml.safe_load(map_path.read_text())
    onto["ontology"].append(entity("Vendor", ["nr"], [rel("nr", "Integer", "OneToOne"), rel("name", "String")]))
    for c in onto["ontology"]:
        if c["concept"] == "PurchaseOrder":
            c["relationships"].append(rel("from_vendor", "Vendor", owner="PurchaseOrder"))
        if c["concept"] == "PurchaseOrderLine":
            c["relationships"].append(rel("received_quantity", "Integer", owner="PurchaseOrderLine"))
    maps["concept_mappings"].append(mapping("Vendor", [("nr", "Purchasing_Vendor.BusinessEntityID")],
                                            [("name", "String", "Purchasing_Vendor.Name")]))
    for cm in maps["concept_mappings"]:
        kids = cm["link_mappings"][0]["children"]
        if cm["concept"] == "PurchaseOrder":
            kids.append({"relationship": "from_vendor", "object_mapping": {"concept": "Vendor", "referent_mappings": [
                {"relationship": "nr", "expression": "Purchasing_PurchaseOrderHeader.VendorID"}]}})
        if cm["concept"] == "PurchaseOrderLine":
            kids.append({"relationship": "received_quantity",
                         "object_mapping": {"concept": "Integer", "expression": "Purchasing_PurchaseOrderDetail.ReceivedQty"}})
    onto_path.write_text(yaml.safe_dump(onto, sort_keys=False, allow_unicode=True))
    map_path.write_text(yaml.safe_dump(maps, sort_keys=False, allow_unicode=True))
    return fd.load("manufacturing", folder, environ=ON)


def stated(f, ws, folder, text):
    keys = EntityKeys(ws, folder)
    return sorted((t, c, v) for t, c, v, _ in fd.stated_keys(f, keys.model, keys, text))


# ---------------------------------------------------------------- C1 (OF-30): the number after an entity word of the foundation

@pytest.mark.parametrize("text, want", [
    ("Purchase Order No. 418", "418"),                 # a number with no letter prefix after "No."
    ("| Purchase order number | 419 |", "419"),        # a header rendered as a two-column table
    ("| 采购订单号 | 418 |", "418"),
    ("采购订单编号：419", "419"),
    ("This notice amends purchase order #418.", "418")])
def test_c1_an_order_number_written_after_an_entity_word_of_the_foundation_names_its_row(off, mfg, tmp_path, text, want):
    f = write_foundation(tmp_path / "f")
    got = stated(f, mfg, tables(tmp_path, DATA), text)
    assert got == [("Purchasing_PurchaseOrderHeader", "PurchaseOrderID", want)]


@pytest.mark.parametrize("text", ["Purchase order 99", "Purchase order 999", "Purchase order 2024-11-02",
                                  "Purchase order: 418-2", "Product 418 units"])
def test_c1_a_short_unknown_or_dated_number_names_nothing(off, mfg, tmp_path, text):
    f = write_foundation(tmp_path / "f")
    data = {**DATA, "Purchasing_PurchaseOrderHeader": {"PurchaseOrderID": ["418", "2024"], "VendorID": ["1498", "1498"]}}
    assert stated(f, mfg, tables(tmp_path, data), text) == []


def test_c1_the_longest_entity_word_wins_where_two_overlap(off, mfg, tmp_path):
    f = with_words(tmp_path / "f", SalesOrder=["订单"])      # 订单 (an order) sits inside 采购订单 (a purchase order)
    data = {**DATA, "Sales_SalesOrderHeader": {**DATA["Sales_SalesOrderHeader"], "SalesOrderID": ["418", "61210"]}}
    folder = tables(tmp_path, data)
    assert stated(f, mfg, folder, "采购订单号：418") == [("Purchasing_PurchaseOrderHeader", "PurchaseOrderID", "418")]
    assert stated(f, mfg, folder, "订单编号：418") == [("Sales_SalesOrderHeader", "SalesOrderID", "418")]


def test_c1_the_document_entity_and_the_key_follow_and_the_switch_off_keeps_none(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    f = write_foundation(tmp_path / "f")
    texts = ["Purchase Order No. 418", "Unit price: 38.49"]
    decide = one_each([(P + "UnitPrice", "38.49")])
    plain, _ = run(mfg, tables(tmp_path, DATA), texts, [P + "UnitPrice"], decide)
    assert not any(table_keys(k, "Purchasing_PurchaseOrderHeader") for k in plain)        # off: as round 3b
    got, _ = run(mfg, tables(tmp_path, DATA), texts, [P + "UnitPrice"], decide, foundation=f)
    price = next(k for k in got if k["definition_id"] == P + "UnitPrice")
    assert [k["key"] for k in table_keys(price, "Purchasing_PurchaseOrderHeader")] == ["Purchasing_PurchaseOrderHeader.PurchaseOrderID=418"]
    assert price["notes"]["foundation"]["entity"] == "PurchaseOrder"


# ---------------------------------------------------------------- C2 (OF-31): what the order's own row names

def test_c2_a_vendor_link_inherits_the_vendor_of_the_order_and_an_unrelated_link_gets_none(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    f = with_vendor(tmp_path / "f")
    texts = ["Purchase order: 418", "Supplier: Northwind Cycles", "Qty received: 550"]
    pairs = [(V + "Name", "Northwind Cycles"), (P + "ReceivedQty", "550")]
    ids = [i for i, _ in pairs]
    plain, _ = run(mfg, tables(tmp_path, TABLES), texts, ids, one_each(pairs))
    assert not table_keys(next(k for k in plain if k["definition_id"] == V + "Name"), "Purchasing_Vendor")   # off
    got, _ = run(mfg, tables(tmp_path, TABLES), texts, ids, one_each(pairs), foundation=f)
    vendor, qty = (next(k for k in got if k["definition_id"] == i) for i in ids)
    assert table_keys(vendor, "Purchasing_Vendor") == [{"key": "Purchasing_Vendor.BusinessEntityID=1498", "how": "inherited",
                                                        "note": table_keys(vendor, "Purchasing_Vendor")[0]["note"]}]
    assert [k["key"] for k in table_keys(qty, "Purchasing_PurchaseOrderHeader")] == ["Purchasing_PurchaseOrderHeader.PurchaseOrderID=418"]
    assert not table_keys(qty, "Purchasing_Vendor")                           # a line is not the vendor's record


def test_c2_a_vendor_the_document_states_keeps_its_own_key(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    f = with_vendor(tmp_path / "f")
    data = {**TABLES, "Purchasing_Vendor": {"BusinessEntityID": ["1498", "1500"], "AccountNumber": ["TRIKES0001", "NORTH0001"],
                                            "Name": ["Trikes", "Northwind Cycles"]}}
    texts = ["Purchase order: 418", "Supplier: Northwind Cycles, account NORTH0001"]
    got, _ = run(mfg, tables(tmp_path, data), texts, [V + "Name"], one_each([(V + "Name", "Northwind Cycles")]), foundation=f)
    vendor = next(k for k in got if k["definition_id"] == V + "Name")
    assert [k["key"] for k in table_keys(vendor, "Purchasing_Vendor")] == ["Purchasing_Vendor.BusinessEntityID=1500"]


# ---------------------------------------------------------------- C3: a header rendered as a two-column table

KV = """| Field | Value |
|---|---|
| Work order no. | 62907 |
| Quantity ordered | 461 |
| Scrap reason | Color incorrect |
"""


def test_c3_a_two_column_label_and_value_table_gives_one_field_per_row(off, monkeypatch):
    before = cut(KV)
    assert [kind for kind, _ in before] == ["table"]                          # off: one passage, as today
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    assert cut(KV) == [("text", "## Field | Value"), ("field", "Work order no.: 62907"), ("field", "Quantity ordered: 461"),
                       ("field", "Scrap reason: Color incorrect")]
    first = "| Work order no. | 62907 |\n|---|---|\n| Quantity | 461 |\n"   # the first pair rendered as the header row
    assert cut(first) == [("field", "Work order no.: 62907"), ("field", "Quantity: 461")]
    data = "| Product number | Qty |\n|---|---|\n| HB-R720 | 461 |\n"         # a product in the first column: no label table
    assert ("field", "HB-R720: 461") not in cut(data)


# ---------------------------------------------------------------- C4 (OF-32): amendments

DUE = M + "Sales_SalesOrderHeader/DueDate"
QTY = M + "Sales_SalesOrderDetail/OrderQty"


def dated(links, ident):
    return {(k["stated_value"], k.get("record_role")) for k in links if k["definition_id"] == ident}


@pytest.mark.parametrize("text, old, new", [
    ("变更前: 交货期限：2022年7月12日 | 变更后: 交货期限：2022年7月19日", "2022年7月12日", "2022年7月19日"),
    ("The delivery date changes from 2024-12-11 to 2024-12-18.", "2024-12-11", "2024-12-18")])
def test_c4_removed_a_change_whose_one_link_names_the_definition_without_a_value_stays_without_a_value(
        off, mfg, tmp_path, monkeypatch, text, old, new):
    # round 3d (E1): the rule that gave such a link the new and the old value is removed. On the round-2 development
    # set it turned one wrong link without a value into two wrong links with values. The link stays as the model gave it.
    about = lambda d: reply(lk(DUE, None, relation="is_about"))   # noqa: E731
    plain, _ = run(mfg, tables(tmp_path, DATA), [text], [DUE], about)
    assert dated(plain, DUE) == {(None, None)}                                 # off: as today
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    got, _ = run(mfg, tables(tmp_path, DATA), [text], [DUE], about)
    assert dated(got, DUE) == {(None, None)}
    assert [k["relation"] for k in got if k["definition_id"] == DUE] == ["is_about"]


def test_c4_two_changes_in_one_passage_leave_a_link_without_a_value_alone(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    text = "The delivery date changes from 2024-12-11 to 2024-12-18 and the quantity from 8 to 10."
    got, _ = run(mfg, tables(tmp_path, DATA), [text], [DUE], lambda d: reply(lk(DUE, None, relation="is_about")))
    assert dated(got, DUE) == {(None, None)}


@pytest.mark.parametrize("head", [("调整前", "调整后"), ("Previous", "Revised"), ("Current value", "New value")])
def test_c4_a_before_and_after_table_with_other_words_gives_change_rows(off, monkeypatch, mfg, tmp_path, head):
    table = f"| Item | {head[0]} | {head[1]} |\n|---|---|---|\n| Order quantity | 6 | 8 |\n"
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    [(kind, text)] = cut(table)
    assert (kind, text) == ("field", f"Order quantity | {head[0]}: 6 | {head[1]}: 8")
    got, _ = run(mfg, tables(tmp_path, DATA), [text], [QTY], lambda d: reply(lk(QTY, "8")))
    assert dated(got, QTY) == {("8", None), ("6", "earlier")}


def test_c4_off_a_before_and_after_table_is_cut_as_today(off):
    assert [k for k, _ in cut("| Item | 调整前 | 调整后 |\n|---|---|---|\n| Order quantity | 6 | 8 |\n")] == ["table"]
