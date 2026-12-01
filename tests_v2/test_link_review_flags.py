"""Pipeline A tasks T2.2 and T2.3 (plan docs/plans/2026-11-25-v2-ontology-ask-review.md). Written before the code.

`V2_LINK_VERIFY=flag`: on a labelled field or a table cell the check per link and the Chinese value guard keep the
proposal and flag it for the reviewer (`notes.flag`); elsewhere they withdraw it as `drop` does. A labelled field the
model left without a link gets one more decision over the definitions its label names that fit the business side of the
document's other links (the label match); its link is always flagged. Replies are scripted; values are made up."""
import json

import pytest

from semantic_pipeline_v2 import link_measures as lm
from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import load_workspace
from test_link_groups import FakeMapper, lk, reply

M = "manufacturing:definition:adventureworks_manufacturing_demo/field/"
ACCOUNT, SALES_QTY, PURCHASE_QTY = M + "Sales_Customer/AccountNumber", M + "Sales_SalesOrderDetail/OrderQty", \
    M + "Purchasing_PurchaseOrderDetail/OrderQty"
UOM, PRICE = M + "Production_UnitMeasure/Name", M + "Sales_SalesOrderDetail/UnitPrice"
PARTY, QTY, UNIT = "买受人: Example Shop（客户编号 AW00000001）", "数量: 7", "计量单位: 台"


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in ("V2_LINK_VERIFY", "V2_LINK_GROUPS", "V2_LINK_ROUND2", "V2_KEY_MATCH", "V2_INTERPRET_PROMPT",
                 "V2_DOC_CONTEXT", "V2_ZH_PARTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("V2_ZH_LINKING", "1")
    monkeypatch.setenv("V2_CANDIDATE_VARIANT", "two_step")   # the default of the pipeline (conftest sets hybrid12)


class Script:
    """Shortlist, decision and check replies by passage; every call is kept."""
    available, model = True, "scripted"

    def __init__(self, short, decide, verdict=lambda d: "yes"):
        self.short, self.decide, self.verdict, self.calls = short, decide, verdict, []

    def complete(self, system, user):
        data = json.loads(user)
        self.calls.append((system, data))
        if "claim" in data:
            return json.dumps({"answer": self.verdict(data), "reason": "the check's reason"})
        if "definitions" in data:
            return json.dumps({"ids": [i for i in self.short(data["passage"]) if i in {d["id"] for d in data["definitions"]}]})
        return self.decide(data)


def build(ws, texts, ids, chat, keys=None, kinds=None):
    rows = [{"chunk_id": f"c{n}", "source_id": "src:x", "source_revision": "a" * 64, "start_offset": 0,
             "end_offset": len(t), "page": 0, "text": t, "speaker": None,
             "element_kind": (kinds or {}).get(t, "field" if ": " in t and "\n" not in t else "text")}
            for n, t in enumerate(texts)]
    return build_links(ws, rows, FakeMapper(ws, ids), Interpreter(chat), keys or EntityKeys(ws, "/nonexistent"),
                       title="T", source_kind="document")


def of(links, text):
    return [k for k in links if k["span"]["text"] == text]


# ---------------------------------------------------------------- what counts as a labelled field

@pytest.mark.parametrize("text, kind, want", [
    ("数量: 7", "field", True), ("Quantity: 7", "text", True), ("Order quantity：7", None, True),
    ("The buyer ordered 7 units: see the annex.", "text", False), ("数量: 7\n单价: 3", "text", False),
    ("## 一、标的物 · 第1行: X", "text", False)])
def test_labelled_field(text, kind, want):
    assert lm.labelled_field(text, kind) is want


# ---------------------------------------------------------------- T2.2: flag instead of drop

def test_verify_flag_keeps_a_labelled_field_proposal_and_flags_it(off, mfg, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    chat = Script(lambda p: [PRICE], lambda d: reply(lk(PRICE, "12.5")), verdict=lambda d: "no")
    [k] = build(mfg, ["单价: 12.5"], [PRICE], chat)
    assert k["definition_id"] == PRICE and k["status"] == "proposed" and k["notes"]["verify"] == "no"
    assert k["notes"]["flag"] == [{"rule": "verify", "answer": "no", "detail": "the check's reason"}]


def test_verify_flag_still_withdraws_in_prose_and_drop_is_unchanged(off, mfg, monkeypatch):
    prose = "The buyer pays 12.5 for each unit, as agreed."
    for mode, text in (("flag", prose), ("drop", "单价: 12.5")):
        monkeypatch.setenv("V2_LINK_VERIFY", mode)
        chat = Script(lambda p: [PRICE], lambda d: reply(lk(PRICE, "12.5")), verdict=lambda d: "no")
        [k] = build(mfg, [text], [PRICE], chat)
        assert k["definition_id"] is None and [w["rule"] for w in k["notes"]["withdrawn"]] == ["verify"]


def test_value_not_held_stays_withdrawn_in_flag_mode(off, mfg, monkeypatch):
    """Iteration 2 (measured): flagged as about links these were never right in the Chinese contracts."""
    keys = EntityKeys(mfg)   # the demo tables: 台 is no unit name they hold
    chat = Script(lambda p: [UOM], lambda d: reply(lk(UOM, "台")))
    for mode in ("drop", "flag"):
        monkeypatch.setenv("V2_LINK_VERIFY", mode)
        [k] = build(mfg, [UNIT], [UOM], chat, keys)
        assert k["definition_id"] is None and k["notes"]["withdrawn"][0]["rule"] == "guard:zh_value_not_held"


# ---------------------------------------------------------------- T2.3: the label match

def party_and_quantity(chat_decide):
    return Script(lambda p: [ACCOUNT] if p == PARTY else [], chat_decide)


def decide(d):
    if d["passage"] == PARTY:
        return reply(lk(ACCOUNT, "AW00000001"))
    offered = {c["id"] for c in d["candidates"]}
    return reply(lk(SALES_QTY, "7")) if SALES_QTY in offered else reply()


def test_label_match_offers_the_fitting_definitions_of_the_label_and_flags_the_link(off, mfg, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    chat = party_and_quantity(decide)
    links = build(mfg, [PARTY, QTY], [PURCHASE_QTY, ACCOUNT, PRICE, SALES_QTY], chat)
    [k] = of(links, QTY)
    assert k["definition_id"] == SALES_QTY and k["status"] == "proposed" and k["relation"] == "states_value_of"
    assert [f["rule"] for f in k["notes"]["flag"]] == ["label_match"]
    second = [d for s, d in chat.calls if "candidates" in d and d["passage"] == QTY]
    assert len(second) == 1 and [c["id"] for c in second[0]["candidates"]] == [SALES_QTY]   # purchase side excluded
    assert "Customer account number" in second[0]["context"]   # the document's other links name the side
    assert "labelled field" in [s for s, d in chat.calls if d is second[0]][0]
    [party] = of(links, PARTY)
    assert "flag" not in party["notes"]


def test_label_match_needs_flag_mode_and_a_linked_document(off, mfg, monkeypatch):
    chat = party_and_quantity(decide)
    links = build(mfg, [PARTY, QTY], [PURCHASE_QTY, ACCOUNT, SALES_QTY], chat)
    assert of(links, QTY)[0]["definition_id"] is None and not [d for s, d in chat.calls if "candidates" in d and d["passage"] == QTY]
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    chat = party_and_quantity(decide)
    [k] = build(mfg, [QTY], [PURCHASE_QTY, SALES_QTY], chat)   # no other link: the side is unknown
    assert k["definition_id"] is None and not [d for s, d in chat.calls if "candidates" in d]


def test_label_match_abstention_keeps_the_first_record(off, mfg, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    chat = party_and_quantity(lambda d: reply(lk(ACCOUNT, "AW00000001")) if d["passage"] == PARTY else reply())
    [k] = of(build(mfg, [PARTY, QTY], [ACCOUNT, SALES_QTY], chat), QTY)
    assert k["definition_id"] is None and k["notes"]["labelMatch"]["offered"] == [SALES_QTY]
