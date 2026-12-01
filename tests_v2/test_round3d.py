"""Round 3d (27 November 2026): the record key from the data (E2), cases OF-36 and OF-37 of
docs/plans/2026-11-26-v2-ontology-foundation.md section 13.

A number in the header of a document names a record when it is a row of exactly one entity of the foundation and other
values the document states match that row. The label before the number does not matter. Made-up tables; model replies
are scripted test doubles. The rule sits behind V2_RECORD_KEYS with V2_FOUNDATION; each test also checks a switch off.
"""
import pytest

from test_key_match import tables
from test_link_groups import M
from test_ontology_foundation import DATA, write_foundation
from test_round3b_forms import SWITCHES, one_each, run, table_keys
from test_round3c import with_vendor
from semantic_pipeline_v2 import foundation as fd
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace

PO, P = "Purchasing_PurchaseOrderHeader", M + "Purchasing_PurchaseOrderDetail/"
ROWS = {**DATA,
        PO: {"PurchaseOrderID": ["418", "419"], "VendorID": ["1498", "1498"],
             "OrderDate": ["2024-11-02 00:00:00.000", "2024-10-01 00:00:00.000"],
             "ShipDate": ["2024-11-11 00:00:00.000", "2024-10-09 00:00:00.000"], "SubTotal": ["6987.7500", "120.0000"]},
        "Purchasing_Vendor": {"BusinessEntityID": ["1498"], "AccountNumber": ["TRIKES0001"], "Name": ["Northwind Cycles"]}}
FORM = ["Supplier Order Sheet", "Reference: 418", "Placed with: Northwind Cycles", "Date placed: 2024/11/02",
        "Unit price: 38.49"]


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


def header(mfg, tmp_path, data, text):
    f = write_foundation(tmp_path / "f")
    keys = EntityKeys(mfg, tables(tmp_path, data))
    return [(t, k, v) for t, k, v, _ in fd.header_keys(f, keys.model, keys, text)]


@pytest.mark.parametrize("text", [
    "Supplier Order Sheet\nReference 418\nPlaced with Northwind Cycles\nDate placed 2024/11/02",
    "来料验收记录\n对应采购单 418  供货单位 Northwind Cycles  下达日 2024年11月2日",
    "Job card | Ref. PO-418 | Supplier Northwind Cycles | Amount 6,987.75"])
def test_e2_a_header_number_whose_row_agrees_with_two_stated_values_is_the_record_key(off, mfg, tmp_path, text):
    assert header(mfg, tmp_path, ROWS, text) == [(PO, "PurchaseOrderID", "418")]


@pytest.mark.parametrize("text", [
    "Reference 418\nPlaced with Northwind Cycles\nDate placed 2024/01/09",    # one value agrees: not enough
    "Reference 418\nPlaced with Southwind Bikes\nDate placed 2024/01/09",     # no value agrees
    "Reference 418\nNorthwind Cycles\nQuantity 418",                          # the number itself is no agreement
    "Reference 418\nPlaced 2024/11/02\nShipped 2024/11/11"])                  # all dates of the row count as one
def test_e2_of37_values_that_do_not_match_the_row_give_no_key(off, mfg, tmp_path, text):
    assert header(mfg, tmp_path, ROWS, text) == []


def test_e2_of37_a_number_that_is_an_agreeing_row_of_two_entities_gives_no_key(off, mfg, tmp_path):
    data = {**ROWS, "Sales_SalesOrderHeader": {"SalesOrderID": ["418"], "SalesOrderNumber": ["SO418"],
                                               "CustomerID": ["29847"], "OrderDate": ["2024-11-02 00:00:00.000"],
                                               "SubTotal": ["6987.7500"]}}
    text = "Reference 418\nDate 2024-11-02\nAmount 6,987.75"
    assert header(mfg, tmp_path, ROWS, text) == [(PO, "PurchaseOrderID", "418")]
    assert header(mfg, tmp_path, data, text) == []


def test_e2_a_number_after_the_header_names_nothing(off, mfg, tmp_path):
    text = "Supplier Order Sheet\n" + "Terms and notes of the order. " * 30 + "\nReference 418 Northwind Cycles 2024-11-02"
    assert header(mfg, tmp_path, ROWS, text) == []


def test_e2_a_line_field_inherits_the_key_found_from_the_data_and_a_switch_off_gives_none(off, mfg, tmp_path, monkeypatch):
    decide = one_each([(P + "UnitPrice", "38.49")])
    f = write_foundation(tmp_path / "f")
    price = lambda links: next(k for k in links if k["definition_id"] == P + "UnitPrice")   # noqa: E731
    plain, _ = run(mfg, tables(tmp_path, ROWS), FORM, [P + "UnitPrice"], decide, foundation=f)
    assert not table_keys(price(plain), PO)                                    # V2_RECORD_KEYS off: as round 3c
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    no_foundation, _ = run(mfg, tables(tmp_path, ROWS), FORM, [P + "UnitPrice"], decide)
    assert not table_keys(price(no_foundation), PO)                            # V2_FOUNDATION off: as round 3c
    got, _ = run(mfg, tables(tmp_path, ROWS), FORM, [P + "UnitPrice"], decide, foundation=f)
    assert [k["key"] for k in table_keys(price(got), PO)] == [f"{PO}.PurchaseOrderID=418"]
    ref = next(k for k in got if k["span"]["text"] == "Reference: 418")
    assert [(k["key"], k["how"]) for k in table_keys(ref, PO)] == [(f"{PO}.PurchaseOrderID=418", "stated")]


def test_e2_the_record_that_the_found_row_names_is_inherited_by_its_own_links(off, mfg, tmp_path, monkeypatch):
    # The row of the purchase order names its vendor (a foundation with a vendor entity); a vendor link inherits that key, as round 3c does for a worded key.
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    v, price = M + "Purchasing_Vendor/Name", P + "UnitPrice"
    decide = one_each([(v, "Northwind Cycles"), (price, "38.49")])
    got, _ = run(mfg, tables(tmp_path, ROWS), FORM, [v, price], decide, foundation=with_vendor(tmp_path / "f"))
    vendor = next(k for k in got if k["definition_id"] == v)
    assert [(k["key"], k["how"]) for k in table_keys(vendor, "Purchasing_Vendor")] == [
        ("Purchasing_Vendor.BusinessEntityID=1498", "inherited")]
    assert not table_keys(next(k for k in got if k["definition_id"] == price), "Purchasing_Vendor")
