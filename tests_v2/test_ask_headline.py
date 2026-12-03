"""A7 of docs/plans/2026-12-01-v2-ask-ontology-lookup.md (AO-17 to AO-19): the answer card's large conclusion is the
answer's own short stated conclusion, or absent. Each observed fault of 1 December is reproduced from a scripted model
reply. Synthetic passages; fake database; no model call, no server."""
import json

from pydantic_ai.models.function import FunctionModel
import pytest

import semantic_pipeline_v2.answer_path as ap

from semantic_pipeline_v2 import ask_agent
from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import Index
from test_ask_agent_loop import OK, Script, understood
from test_ask_lookup import ADMIN, MFG, ORDER, ROW, WANTED, FakeDB, _defs, session  # noqa: F401 - _defs: autouse

DOC = "SYN-DOC-01"
TEXT = (f"Synthetic agreement {DOC}. Article 5: The warranty period is 18 months from delivery. "
        "Article 9: A late delivery costs a penalty of 1 per mille of the order value per day.")
QUESTION = "What warranty period and late penalty does the synthetic agreement state?"


@pytest.fixture(autouse=True)
def _loop_only(monkeypatch):
    monkeypatch.setenv("V2_ASK_PLAN", "0")


def document_session(text=TEXT):
    ws = load_workspace(MFG)
    ws = {**ws, "sources": [*ws["sources"], {"id": DOC, "title": DOC, "kind": "synthetic-document"}]}
    return Session(QUESTION, ws, ADMIN, database=FakeDB(), chunks=Index({DOC: text}), links=lambda: [],
                   entity_keys=EntityKeys(load_workspace(MFG)))


SENTENCE = "The warranty period is 18 months; the penalty is 1 per mille per day."


def run(value, sentence=SENTENCE, text=TEXT, cite=True, words="warranty period"):
    """(the reply the page receives, the evaluator's input, the session) for a document answer whose value is `value`."""
    s = document_session(text)
    quote = "The warranty period is 18 months from delivery." if text == TEXT else text
    script = Script(understood(kind="document", concepts=["warranty period"]), ("tool", "search_passages", {"words": words}),
                    ("answer", {"value_from": "P1", "value": value, "sentence": sentence, "facts": [],
                                "citations": [{"passage_id": "P1", "quote": quote}] if cite else [], "assumed": []}), OK)
    out = loop.run(s, QUESTION, [], model=FunctionModel(script))
    assert out["kind"] == "answer", out
    judged = json.loads(script.seen[-1][-1].parts[-1].content)
    return ask_agent._reply(out, QUESTION, MFG), judged, script


def answered(value, sentence=SENTENCE, text=TEXT, words="warranty period"):
    return run(value, sentence, text, words=words)[0]


def test_ao17_a_value_not_copied_whole_never_heads_the_card_with_a_figure_picked_out_of_it():
    reply = answered("18 months, and 1 per mille per day")          # not one span of the passage: "18" was picked out
    assert reply["conclusion"] is None, reply["conclusion"]


def test_ao17_the_digits_of_a_document_identifier_never_head_the_card():
    reply = answered(f"{DOC} Article 5: 18 months")                   # observed "01"
    assert reply["conclusion"] is None, reply["conclusion"]


def test_a_rate_picked_out_of_the_text_never_heads_the_card():
    reply = answered("penalty: 1 per mille, warranty: 18 months")    # observed "1"
    assert reply["conclusion"] is None, reply["conclusion"]


def test_ao18_a_whole_passage_sentence_is_no_headline_and_the_answer_text_leads():
    sentence = "Article 9: A late delivery costs a penalty of 1 per mille of the order value per day."
    reply = answered(sentence)
    assert reply["conclusion"] is None and reply["summary"], reply


def test_the_answer_s_own_short_stated_conclusion_heads_the_card():
    reply = answered("18 months")
    assert reply["conclusion"] == "18 months"


def test_a_bare_figure_copied_alone_is_no_headline():
    reply = answered("01")
    assert reply["conclusion"] is None


def test_ao19_a_data_answer_with_one_value_keeps_its_headline():
    s = session(ORDER, FakeDB([{"a1": 1636}]))
    script = Script(understood(concepts=["purchase order"]),
                    ("tool", "lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": ["from_vendor.nr"]}),
                    ("answer", {"value_from": "F1", "facts": ["F1"], "citations": [], "assumed": [], "sentence": "Vendor 1636."}), OK)
    out = loop.run(s, ORDER, [], model=FunctionModel(script))
    assert ask_agent._reply(out, ORDER, MFG)["conclusion"] == 1636


# ---------------------------------------------------------------- fix round 3

FIGURES = {"1", "01", "18"}


@pytest.mark.parametrize("value", ["18 months, and 1 per mille per day", f"{DOC} Article 5: 18 months",
                                   "penalty: 1 per mille, warranty: 18 months"])
def test_r3_i2_no_figure_is_picked_out_anywhere_and_no_retry_is_asked(value):
    reply, judged, script = run(value, cite=False)
    assert reply["conclusion"] is None
    assert not [c for c in reply["citations"] if str(c.get("span")).strip() in FIGURES], reply["citations"]
    assert judged["answer"]["value"] == SENTENCE, judged["answer"]
    assert not [c for c in judged["cited_passages"] if str(c.get("quote")).strip() in FIGURES], judged["cited_passages"]
    assert script.requests == 4                 # understand, search, answer, evaluator: no retry, no extra request


def test_r3_i2_the_older_path_still_takes_the_first_number_as_written():
    clause = ap._norm(TEXT)
    assert ap._as_written("number", "18 months, and 1 per mille per day", clause) == "18"
    assert ap._as_written("number", f"{DOC} Article 5: 18 months", clause) == "01"
    assert ap._as_written("number", "18 months", clause) == "18 months"


def test_r3_i3_a_short_value_with_sentence_punctuation_is_no_headline():
    text = "Synthetic memo. Delivery is late. A penalty applies."
    assert answered("Delivery is late.", sentence="Delivery is late.", text=text, words="delivery late")["conclusion"] is None


def test_r3_i3_a_long_value_without_punctuation_is_no_headline():
    assert answered("The warranty period is 18 months from delivery")["conclusion"] is None


@pytest.mark.parametrize("value, text", [
    ("2024-11-27", "Synthetic notice. The goods were shipped on 2024-11-27 by sea."),
    ("27/11/2024", "Synthetic notice. The goods were shipped on 27/11/2024 by sea."),
    ("Synthetic Trading Co. Ltd", "Synthetic notice. The goods were supplied by Synthetic Trading Co. Ltd under the frame agreement."),
])
def test_r3_a_date_or_a_name_with_an_inner_full_stop_keeps_its_headline(value, text):
    words = "goods supplied" if "supplied" in text else "goods shipped"
    assert answered(value, sentence=f"{value}.", text=text, words=words)["conclusion"] == value


def test_r3_the_span_match_ignores_spaces_between_cjk_and_digits_and_shows_the_passage_s_form():
    text = "合成協議。第五條：保固期間為18個月，自交貨日起算。"
    assert answered("18 個月", sentence="保固期間為18個月。", text=text, words="保固期間")["conclusion"] == "18個月"


def test_r3_a_bare_number_never_heads_a_document_answer():
    assert answered("18")["conclusion"] is None


# ---------------------------------------------------------------- A8 (2 December 2026): a record answer of several attributes

def record_run(attributes, row, answer, db=None, before=None):
    """The reply of a lookup answer of purchase order 4004. `before`: facts a query returned earlier in the run."""
    s = session(ORDER, db or FakeDB([row]))
    for fact in before or ():
        s.facts[f"F{len(s.facts) + 1}"] = fact
        s.outputs.append(json.dumps(fact))
    script = Script(understood(concepts=["purchase order"]),
                    ("tool", "lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": attributes}),
                    ("answer", {"citations": [], "assumed": [], **answer}), OK)
    out = loop.run(s, ORDER, [], model=FunctionModel(script))
    assert out["kind"] == "answer", out
    return ask_agent._reply(out, ORDER, MFG)


ALL = {"a1": 4004, "a2": "Synthetic Vendor One", "a3": "OVERSEAS - DELUXE", "a4": "2024-11-27"}
SAID = "Synthetic Vendor One; OVERSEAS - DELUXE; shipped 2024-11-27."


def test_a8_the_record_key_the_person_typed_never_heads_the_card():
    reply = record_run(["nr", *WANTED], ALL, {"value_from": "F1", "facts": ["F1", "F2", "F3", "F4"], "sentence": SAID})
    assert reply["conclusion"] is None and reply["summary"] == SAID, reply["conclusion"]
    alone = record_run(["nr"], {"a1": 4004}, {"value_from": "F1", "facts": ["F1"], "sentence": "Purchase order 4004."})
    assert alone["conclusion"] is None, alone["conclusion"]


def test_a8_several_attributes_of_one_record_have_no_headline_whichever_fact_value_from_names():
    shipped = {"definition": "manufacturing:definition:adventureworks_manufacturing_demo/field/Purchasing_PurchaseOrderHeader/ShipDate",
               "label": "Ship date", "value": "2024-11-27", "filters": {"PurchaseOrderID": "4004"}, "kind": "field",
               "usedDefinitions": [], "plan": {"measure": "field/Purchasing_PurchaseOrderHeader/ShipDate", "aggregate": "value"}}
    reply = record_run(WANTED[:2], {"a1": "Synthetic Vendor One", "a2": "OVERSEAS - DELUXE"},
                       {"value_from": "F1", "facts": ["F1", "F2", "F3"], "sentence": SAID}, before=[shipped])
    assert reply["conclusion"] is None and reply["summary"] == SAID, reply["conclusion"]


def test_a8_a_single_attribute_lookup_keeps_its_headline():
    reply = record_run(["from_vendor.name"], {"a1": "Synthetic Vendor One"},
                       {"value_from": "F1", "facts": ["F1"], "sentence": "The vendor is Synthetic Vendor One."})
    assert reply["conclusion"] == "Synthetic Vendor One", reply["conclusion"]


def test_a8_a_comparison_of_two_attributes_keeps_its_headline():
    s = session(ORDER, FakeDB([{"a1": 120.5, "a2": 100}]))
    script = Script(understood(concepts=["purchase order"]),
                    ("tool", "lookup", {"entity": "PurchaseOrder", "key_values": ["4004"], "attributes": ["total_due", "subtotal"]}),
                    ("tool", "compare", {"a": "F1", "b": "F2", "op": "difference"}),
                    ("answer", {"value_from": "K1", "facts": ["F1", "F2"], "citations": [], "assumed": [],
                                "sentence": "The total due is 20.5 above the subtotal."}), OK)
    out = loop.run(s, ORDER, [], model=FunctionModel(script))
    assert ask_agent._reply(out, ORDER, MFG)["conclusion"] == 20.5, out


def test_a8_a_query_only_answer_of_several_facts_keeps_its_headline():
    s = session(ORDER, FakeDB())
    for i, (label, value) in enumerate((("Order count", 12), ("Line count", 30)), 1):
        s.facts[f"F{i}"] = {"definition": f"metric/m{i}", "label": label, "value": value, "filters": {"Year": "2024"},
                            "kind": "metric", "plan": {}}
        s.outputs.append(json.dumps(s.facts[f"F{i}"]))
    a = loop.Answer(value_from="F1", facts=["F1", "F2"], sentence="12 orders; 30 lines.")
    s.conclusion = loop.check_answer(s, a)
    assert loop._headline(s, a) == 12


# ---------------------------------------------------------------- A8 refinement (2 December 2026): identities are not asked for

NAMED = {"a1": 4004, "a2": 1492, "a3": "Synthetic Vendor One"}
IDENTIFIED = ["nr", "from_vendor.nr", "from_vendor.name"]


@pytest.mark.parametrize("pointed", ["F1", "F2", "F3"])
def test_a8r_one_attribute_read_beside_identities_heads_the_card_whichever_fact_value_from_names(pointed):
    reply = record_run(IDENTIFIED, NAMED, {"value_from": pointed, "facts": ["F1", "F2", "F3"],
                                           "sentence": "The vendor of purchase order 4004 is Synthetic Vendor One (vendor 1492)."})
    assert reply["conclusion"] == "Synthetic Vendor One", (pointed, reply["conclusion"])


def test_a8r_an_answer_of_identities_only_keeps_the_a8_rule():
    said = "Purchase order 4004 is from vendor 1492."
    own = record_run(IDENTIFIED[:2], {"a1": 4004, "a2": 1492}, {"value_from": "F1", "facts": ["F1", "F2"], "sentence": said})
    assert own["conclusion"] is None, own["conclusion"]                   # the key the person typed
    other = record_run(IDENTIFIED[:2], {"a1": 4004, "a2": 1492}, {"value_from": "F2", "facts": ["F1", "F2"], "sentence": said})
    assert other["conclusion"] == 1492, other["conclusion"]               # as before A8: the fact's value


def test_a8r_identities_beside_several_attributes_still_give_no_headline():
    reply = record_run(["nr", "from_vendor.nr", *WANTED], {"a1": 4004, "a2": 1492, "a3": "Synthetic Vendor One",
                                                            "a4": "OVERSEAS - DELUXE", "a5": "2024-11-27"},
                       {"value_from": "F3", "facts": ["F1", "F2", "F3", "F4", "F5"], "sentence": SAID})
    assert reply["conclusion"] is None, reply["conclusion"]


# ---------------------------------------------------------------- whole-branch fix round (2 December 2026)

def test_wb_0_one_lookup_attribute_beside_a_query_fact_named_by_value_from_keeps_today_s_headline():
    counted = {"definition": "metric/m1", "label": "Order count", "value": 12, "filters": {"Year": "2024"}, "kind": "metric", "plan": {}}
    reply = record_run(["from_vendor.name"], {"a1": "Synthetic Vendor One"},
                       {"value_from": "F1", "facts": ["F1", "F2"], "sentence": "12 orders; Synthetic Vendor One."}, before=[counted])
    assert reply["conclusion"] == 12, reply["conclusion"]


def test_wb_i2_a_comparison_of_lookup_facts_says_the_latest_date_under_assumed(monkeypatch):
    from test_ask_lookup_round2 import Dated, LATEST
    s = session("Is the segment of customer C00042 its risk rating?", Dated([{"a1": "Retail", "a2": "Retail"}]), dataset="financial-services")
    script = Script(understood(concepts=["customer segment"]),
                    ("tool", "lookup", {"entity": "Customer", "key_values": ["C00042"], "attributes": ["segment", "risk_rating"]}),
                    ("tool", "compare", {"a": "F1", "b": "F2", "op": "=="}),
                    ("answer", {"value_from": "K1", "facts": [], "citations": [], "assumed": [], "sentence": "Yes, both are Retail."}), OK)
    out = loop.run(s, "Is the segment of customer C00042 its risk rating?", [], model=FunctionModel(script))
    assert out["kind"] == "answer" and out["conclusion"] is True, out
    assert out["assumed"] == [ap.NOTE_LATEST.format(day=ap._spoken(LATEST))], out["assumed"]


def test_wb_m1_a_numeric_key_value_is_accepted_without_a_retry():
    s = session(ORDER, FakeDB([{"a1": "Synthetic Vendor One"}]))
    script = Script(understood(concepts=["purchase order"]),
                    ("tool", "lookup", {"entity": "PurchaseOrder", "key_values": [4004], "attributes": ["from_vendor.name"]}),
                    ("answer", {"value_from": "F1", "facts": ["F1"], "citations": [], "assumed": [], "sentence": "Synthetic Vendor One."}), OK)
    out = loop.run(s, ORDER, [], model=FunctionModel(script))
    assert out["kind"] == "answer" and script.requests == 4 and s.facts, (out, script.requests)
