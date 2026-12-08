"""Offer reach (plan docs/plans/2026-12-07-v2-offer-reach.md), R-1 to R-8: with V2_OFFER_REACH on, the fields offered for a
document include those of every entity the document's entity holds. Unset, the offer is the one of the base commit, frozen in fixtures/offer_reach/base_offers.json."""
import json
from pathlib import Path

import pytest
import yaml

from semantic_pipeline_v2 import foundation as fd
from test_key_match import tables
from test_ontology_foundation import DATA, M, SALES_PRICE, lk, offered, reply, run
from semantic_pipeline_v2.workspace import load_workspace

BASE = json.loads((Path(__file__).parent / "fixtures/offer_reach/base_offers.json").read_text())
STORE_FIELDS = lambda fs: [f for f in fs if f.startswith("Sales_Store.")]   # noqa: E731
LINE_FIELDS = lambda fs: [f for f in fs if f.startswith("Purchasing_PurchaseOrderDetail.")]   # noqa: E731


def given(dataset):
    return fd.Foundation(*(yaml.safe_load(p.read_text(encoding="utf-8")) for p in fd.files(dataset)))


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv("V2_OFFER_REACH", raising=False)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("V2_OFFER_REACH", "1")


@pytest.mark.parametrize("dataset", ["manufacturing", "finance"])
def test_r1_off_the_offer_is_the_one_of_the_base_commit(off, dataset):
    f = given(dataset)
    assert sorted(f.bound) == sorted(BASE[dataset])
    assert {e: f.offered_fields(e) for e in f.bound} == BASE[dataset]


@pytest.mark.parametrize("dataset", ["manufacturing", "finance"])
def test_r2_r6_r8_on_the_offer_starts_with_the_off_list_and_grows_by_at_most_10(off, monkeypatch, dataset):
    f = given(dataset)
    monkeypatch.setenv("V2_OFFER_REACH", "1")
    over = []
    for e in f.bound:
        got, base = f.offered_fields(e), BASE[dataset][e]
        assert got[:len(base)] == base and len(set(got)) == len(got)
        added = got[len(base):]
        if len(added) > 10:
            over.append((e, len(added)))   # R-6: reported for every entity, not only the first
        near = f.neighbourhood(e)
        want = [x for x in f.holds(e) if x not in near]
        assert added == list(dict.fromkeys(g for x in sorted(want) for g in f.bound[x]["all"] if g not in base))
        print(f"R6 {dataset} {e}: off {len(base)} on {len(got)} added {len(added)}")
    assert not over, over



def test_r3_a_sales_order_is_offered_the_reseller_store_fields_only_when_on(off, monkeypatch):
    f = given("manufacturing")
    assert STORE_FIELDS(f.offered_fields("SalesOrder")) == []
    monkeypatch.setenv("V2_OFFER_REACH", "1")
    assert STORE_FIELDS(f.offered_fields("SalesOrder"))


def test_r4_on_offers_exactly_what_the_entity_holds_and_no_wider(off, monkeypatch):
    """The offer follows `holds`, the set the entity choice uses. A wider rule (the lines of a vendor's orders) was
    dropped on 8 December 2026: it added up to 44 fields for one entity type to recover one development document."""
    monkeypatch.setenv("V2_OFFER_REACH", "1")
    for dataset in ("manufacturing", "finance"):
        f = given(dataset)
        for entity in f.bound:
            held = {field for e in f.holds(entity) for field in f.bound[e]["all"]}
            assert set(f.offered_fields(entity)) == held, (dataset, entity)
    assert LINE_FIELDS(given("manufacturing").offered_fields("Vendor")) == []


def test_r5_a_sales_order_is_never_offered_purchase_order_line_fields(off, monkeypatch):
    f = given("manufacturing")
    monkeypatch.setenv("V2_OFFER_REACH", "1")
    assert LINE_FIELDS(f.offered_fields("SalesOrder")) == []
    for buying in ("PurchaseOrder", "PurchaseOrderLine", "Vendor"):      # and the other direction: no sales fields for purchasing
        assert [x for x in f.offered_fields(buying) if x.startswith(("Sales_Store.", "Sales_SalesOrderHeader."))] == [], buying


@pytest.mark.parametrize("switch, shown", [(None, False), ("1", True)])
def test_r7_the_decision_list_lists_the_store_fields_only_when_on(off, monkeypatch, tmp_path, switch, shown):
    if switch:
        monkeypatch.setenv("V2_OFFER_REACH", switch)
    ws, store = load_workspace("manufacturing"), M + "Sales_Store/Name"
    texts = ["Sales order: SO71774", "The unit price is 356.898 USD. Store: Bike World."]
    _, chat = run(ws, tables(tmp_path, DATA), texts, [SALES_PRICE, store], lambda d: reply(), foundation=given("manufacturing"))
    seen = {i for ids in offered(chat) for i in ids}
    assert SALES_PRICE in seen and (store in seen) is shown
