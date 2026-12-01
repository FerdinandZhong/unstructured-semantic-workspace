"""Document context and business identifiers (plan 2026-11-25-v2-pipeline-a-round2, C1 to C4). Scripted replies, made-up
texts and tables; relationships come from the semantic models."""
import json

import pytest

from semantic_pipeline_v2 import link_measures as lm
from semantic_pipeline_v2 import zh_text
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_key_match import keys, only, tables
from test_link_groups import M, Recorder, lk, reply
from test_link_round2 import NAMES, Verdicts, build

SO_TOTAL, PO_TOTAL = M + "Sales_SalesOrderHeader/TotalDue", M + "Purchasing_PurchaseOrderHeader/TotalDue"
MINQ, PRICE = M + "Purchasing_ProductVendor/MinOrderQty", M + "Production_Product/ListPrice"
PNUM, SOID = M + "Production_Product/ProductNumber", M + "Sales_SalesOrderHeader/SalesOrderID"
DATA = {"Sales_SalesOrderHeader": {"SalesOrderID": ["51131"]}, "Sales_Customer": {"CustomerID": ["29641"]},
        "Purchasing_PurchaseOrderHeader": {"PurchaseOrderID": ["4001"]},
        "Production_Product": {"ProductID": ["707", "708", "709"], "ProductNumber": ["HL-U509-R", "HL-U509", "HL-U509"]}}


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in (*NAMES, "V2_DOC_CONTEXT", "V2_KEY_RECORDS", "V2_ZH_LINKING", "V2_ZH_PARTS"):
        monkeypatch.delenv(name, raising=False)


def test_c1_the_documents_keys_are_shown_to_both_calls_and_off_shows_nothing(off, mfg, tmp_path, monkeypatch):
    f, texts = tables(tmp_path, DATA), ["Sales order 51131 is confirmed.", "The total is 120.50."]
    for mode, shown in (("", False), ("show", True)):
        monkeypatch.setenv("V2_DOC_CONTEXT", mode)
        monkeypatch.setenv("V2_LINK_VERIFY", "note")
        chat = Verdicts(lambda d: reply(lk(SO_TOTAL, "120.50")) if "120.50" in d["passage"] else reply(),
                        lambda d: json.dumps({"answer": "yes", "reason": "r"}))
        build(mfg, f, texts, [SO_TOTAL], chat)
        assert not any(k["key"].startswith("Sales") for k in build(mfg, f, texts, [SO_TOTAL], chat)[-1]["entity_keys"]
                       if k["how"] == "stated")      # the shown line gives a passage no key of its own
        asked = [json.loads(u)["context"] for _, u in chat.calls]
        assert all(("Records this document names" in c and "SalesOrderHeader" in c) is shown for c in (asked[-1], chat.asked[0]["context"]))


@pytest.mark.parametrize("key_text, kept", [("Sales order 51131 is confirmed.", {SO_TOTAL}),
                                            ("Purchase order 4001 is confirmed.", {PO_TOTAL}), ("No key here.", {SO_TOTAL, PO_TOTAL})])
def test_c2_check_withdraws_a_sibling_table_the_documents_records_exclude(off, mfg, tmp_path, monkeypatch, key_text, kept):
    monkeypatch.setenv("V2_DOC_CONTEXT", "check")
    f = tables(tmp_path, DATA)
    out = build(mfg, f, [key_text, "The total is 120.50."], [SO_TOTAL, PO_TOTAL], lambda d: reply(
        lk(SO_TOTAL, "120.50"), lk(PO_TOTAL, "120.50")) if "120.50" in d["passage"] else reply())
    assert {k["definition_id"] for k in out if k["definition_id"]} == kept


def test_c2_a_customers_minimum_is_not_a_vendor_field_but_a_product_field_stays(off, mfg, tmp_path):
    ek = EntityKeys(mfg, tables(tmp_path, DATA))
    assert not lm.fits_document(ek, "Purchasing_ProductVendor", {"Sales_Customer", "Production_Product"})
    assert lm.fits_document(ek, "Production_Product", {"Sales_Customer"})
    assert lm.fits_document(ek, "Purchasing_ProductVendor", {"Production_Product"})
    assert lm.fits_document(ek, "Purchasing_ProductVendor", set())


def test_c3_a_business_identifier_resolves_to_its_record_only_when_unique(off, mfg, tmp_path, monkeypatch):
    f = tables(tmp_path, DATA)
    say = lambda v: lambda d: reply(lk(PNUM, v))  # noqa: E731
    plain = only(build(mfg, f, "Product HL-U509-R.", [PNUM], say("HL-U509-R")), PNUM)
    assert "keyMatch" not in plain["notes"] and "Production_Product.ProductID=707" not in keys(plain)
    monkeypatch.setenv("V2_KEY_RECORDS", "1")
    got = only(build(mfg, f, "Product HL-U509-R.", [PNUM], say("HL-U509-R")), PNUM)
    assert "Production_Product.ProductID=707" in keys(got) and got["notes"]["keyMatch"][0]["step"] == "business_identifier"
    twice = only(build(mfg, f, "Product HL-U509.", [PNUM], say("HL-U509")), PNUM)
    assert not any(k.startswith("Production_Product") for k in keys(twice)) and twice["status"] == "proposed"


def test_c4_the_parts_of_the_chinese_switch(off, monkeypatch):
    assert not any(zh_text.enabled(p) for p in zh_text.PARTS)
    monkeypatch.setenv("V2_ZH_PARTS", "gloss")
    assert not zh_text.enabled("gloss")          # the main switch is off
    monkeypatch.setenv("V2_ZH_LINKING", "1")
    assert [p for p in zh_text.PARTS if zh_text.enabled(p)] == ["gloss"]
    monkeypatch.delenv("V2_ZH_PARTS")
    assert all(zh_text.enabled(p) for p in zh_text.PARTS) and zh_text.enabled()


# ---------------------------------------------------------------- T2.1: the rule that withdrew each link

def _removed(link):
    assert link["definition_id"] is None
    return {w["definition_id"]: w for w in link["notes"]["withdrawn"]}


def test_t21_a_guard_is_recorded_with_its_name_and_reason(off, mfg, tmp_path):
    from semantic_pipeline_v2.evidence_links import build_links
    from semantic_pipeline_v2.interpreter import Interpreter
    from test_link_groups import FakeMapper
    mapper = FakeMapper(mfg, [SO_TOTAL])
    mapper.constrained = {SO_TOTAL}
    rows = [{"chunk_id": "c0", "source_id": "src:x", "source_revision": "a" * 64, "start_offset": 0, "end_offset": 20,
             "page": 0, "text": "The total is 120.50.", "speaker": None}]
    [k] = build_links(mfg, rows, mapper, Interpreter(Recorder(lambda d: reply(lk(SO_TOTAL, "120.50")))),
                      EntityKeys(mfg, tables(tmp_path, DATA)), title="T", source_kind="adverse-media")
    w = _removed(k)[SO_TOTAL]
    assert w["rule"] == "guard:allegation_cannot_supply_recorded_field" and w["detail"]


def test_t21_the_document_context_check_is_recorded(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_DOC_CONTEXT", "check")
    out = build(mfg, tables(tmp_path, DATA), ["Purchase order 4001 is confirmed.", "The total is 120.50."], [SO_TOTAL, PO_TOTAL],
                lambda d: reply(lk(SO_TOTAL, "120.50"), lk(PO_TOTAL, "120.50")) if "120.50" in d["passage"] else reply())
    sibling = [k for k in out if k["definition_id"]]
    assert {k["definition_id"] for k in sibling} == {PO_TOTAL}
    assert [w["definition_id"] for w in sibling[0]["notes"]["withdrawn"]] == [SO_TOTAL]   # recorded beside a surviving link
    assert sibling[0]["notes"]["withdrawn"][0]["rule"] == "document_context"
    assert sibling[0]["notes"]["withdrawn"][0]["detail"]


def test_t21_the_check_per_link_keeps_its_answer_and_reason(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "drop")
    chat = Verdicts(lambda d: reply(lk(SO_TOTAL, "120.50")), lambda d: json.dumps({"answer": "no", "reason": "not a total"}))
    [k] = build(mfg, tables(tmp_path, DATA), "The total is 120.50.", [SO_TOTAL], chat)
    assert _removed(k)[SO_TOTAL] == {"definition_id": SO_TOTAL, "rule": "verify", "detail": "no: not a total"}
