"""Five fixes to the Ask chat (24 November 2026): masking proof, a result is not a filter, relative periods,
"that call" in a write follow-up, and questions about the data itself. Every model is a fake; all data is made up."""
import json
from datetime import date

import pytest

from semantic_pipeline_v2 import ask_actions, periods, ui_lang
from semantic_pipeline_v2.ask_router import WHY, route
from test_answer_plan import MFG, Script, plan
from test_ask_history import Chat, route_step, served, standalone_is  # noqa: F401  (served is a fixture)
from test_identifier_mask import VALUES, _Reply
import semantic_pipeline_v2.answer_path as ap

COUNT = {"text": "What was the CASA transaction count on 6 November 2026?", "status": "answered",
         "said": "CASA transaction count: 168"}
CALL = {"text": "What amount did the customer dispute on the call of 6 November 2026?", "status": "answered",
        "said": "The customer disputed $879.90.", "cited": ["call-1"]}


# ---------------------------------------------------------------- F1: masking holds for every field of an ask reply

def test_f1_every_field_of_an_ask_reply_is_masked_for_a_reader():
    reply = {"tool": "answer", "question": "which customer was that?",
             "questionStandalone": "Identify the customer CUS48271 who disputed an amount.",
             "result": {"conclusion": "CUS48271", "summary": "Caller CUS48271.", "reason": "x CUS48271",
                        "facts": [{"value": "CUS48271", "filters": {"CustomerID": "CUS48271"}, "sql": "WHERE c = 'CUS48271'"}],
                        "citations": [{"quote": "my ID is CUS48271"}], "hints": [{"label": "CUS48271", "text": "about CUS48271"}],
                        "understood": "CUS48271"},
             "trace": [{"key": "plan", "detail": {"note": "CUS48271"}}]}
    request = _Reply("/api/ask")
    request.server.identifier_values = {**VALUES, "customer": {"CUS48271"}}
    request.send_json(200, reply)
    assert "CUS48271" not in json.dumps(request.sent, ensure_ascii=False) and "•••• 8271" in json.dumps(request.sent, ensure_ascii=False)


# ---------------------------------------------------------------- F2: an earlier result is never a condition

BAD = "List the customers behind the CASA transaction count of 168 on 6 November 2026."
GOOD = "List the customers behind the CASA transaction count on 6 November 2026."


def test_f2_the_prompt_names_the_rule():
    assert "RESULT" in ui_lang.STANDALONE_SYSTEM and "never a condition" in ui_lang.STANDALONE_SYSTEM


def test_f2_a_number_only_the_earlier_answer_said_is_retried_then_used():
    replies = iter([{"english": "which customers are behind this?", "standalone": BAD},
                    {"english": "which customers are behind this?", "standalone": GOOD}])
    chat = Chat(lambda system, user: next(replies))
    out = ui_lang.standalone(chat, "which customers are behind this?", [COUNT])
    assert out["standalone"] == GOOD and len(chat.of(ui_lang.STANDALONE_SYSTEM)) == 2


def test_f2_a_rewrite_that_keeps_a_result_number_twice_is_dropped():
    chat = Chat(standalone_is(BAD))
    assert ui_lang.standalone(chat, "which customers are behind this?", [COUNT])["standalone"] is None


def test_f2_a_decimal_result_is_found_with_or_without_separators():
    turn = {"text": "What was the total CASA transaction value on 6 November 2026?", "status": "answered", "said": "SGD 912,178.53"}
    chat = Chat(standalone_is("Show the customer name for the CASA transaction value of 912178.53 on 6 November 2026."))
    assert ui_lang.standalone(chat, "this is from which customer?", [turn])["standalone"] is None


def test_f2_numbers_of_the_new_text_or_the_understood_request_stay():
    turn = {**COUNT, "understood": "What was the CASA transaction count on 6 November 2026 in SGD 2?", "said": "168 and 2"}
    chat = Chat(standalone_is("List customers behind transactions in SGD 2 on 6 November 2026, top 10."))
    out = ui_lang.standalone(chat, "top 10 customers behind that?", [turn])
    assert out["standalone"] and chat.calls and len(chat.calls) == 1


# ---------------------------------------------------------------- F3: relative periods against the data's latest date

ANCHOR = date(2025, 11, 30)


@pytest.mark.parametrize("text, expect", [
    ("How many orders were placed last year?", "How many orders were placed in 2024?"),
    ("How many orders were placed in the last year?", "How many orders were placed in 2024?"),
    ("Orders this year", "Orders in 2025"),
    ("Orders last month", "Orders in October 2025"),
    ("Orders this month", "Orders in November 2025"),
    ("Orders last quarter", "Orders in Q3 2025"),
    ("Orders this quarter", "Orders in Q4 2025"),
    ("Orders year to date", "Orders from 1 January 2025 to 30 November 2025"),
])
def test_f3_relative_words_resolve_against_the_anchor(text, expect):
    out, said = periods.relative(text, ANCHOR)
    assert out == expect and said
    assert not periods.parse_periods(out)[1]                       # the one parser reads the result


def test_f3_january_looks_back_over_the_year_end():
    assert periods.relative("Orders last month", date(2026, 1, 15))[0] == "Orders in December 2025"
    assert periods.relative("Orders last quarter", date(2026, 2, 1))[0] == "Orders in Q4 2025"


def test_f3_text_without_relative_words_is_unchanged():
    assert periods.relative("Orders in 2023", ANCHOR) == ("Orders in 2023", [])


def test_f3_the_reply_says_which_period_was_used(served):
    ask, chat, _ = served
    chat.script = Script([plan(measure="metric/sales_ordered_units"), plan(measure="metric/sales_ordered_units", time=["D1"])])
    out = ask("How many units were ordered last year?")
    result = out["result"]
    planned = [json.loads(u)["question"] for u in chat.of(ap.PLAN_SYSTEM)]
    assert "last year" in planned[0] and "last year" not in planned[1]
    assert "date wording" not in json.dumps(result)
    assert any("last year" in c and "latest date" in c for c in result.get("assumed", []))   # T1.5: assumed, not a caveat


# ---------------------------------------------------------------- F4: "that call" is the one file the chat cited

FORMS = [{"id": "call-1", "title": "customer-call.mp3", "kind": "audio"},
         {"id": "pdf-1", "title": "report3.pdf", "kind": "pdf"}, {"id": "pdf-2", "title": "report4.pdf", "kind": "pdf"}]
ROUTING = {"lastAnswer": None, "lastForm": None, "forms": FORMS}
AGENT = {"text": "what did the agent promise?", "status": "answered", "said": "A refund.", "cited": ["call-1"]}


def test_f4_history_keeps_cited_ids_as_clean_strings():
    kept = ask_actions._history([{**CALL, "cited": ["call-1", 7, "x" * 900, "a", "b", "c", "d", "e"]}])
    assert kept[0]["cited"][0] == "call-1" and all(isinstance(c, str) and len(c) <= 300 for c in kept[0]["cited"]) and len(kept[0]["cited"]) <= 4
    assert "cited" not in ask_actions._history([{"text": "q", "cited": "call-1"}])[0]


@pytest.mark.parametrize("text", ["save that call to Iceberg", "write this recording to the lakehouse", "Please save that file to Iceberg"])
def test_f4_that_call_goes_to_the_write_preview(text):
    got = ask_actions._that_file(text, ask_actions._history([CALL, AGENT]), FORMS, ROUTING)
    assert got == {"tool": "write", "args": {"source": {"kind": "call", "sourceId": "call-1"}, "target": "iceberg_cde"}}


def test_f4_a_cited_document_is_a_form_and_wins_over_the_last_answer():
    turn = {"text": "q", "status": "answered", "cited": ["pdf-1"]}
    got = ask_actions._that_file("save that document to Iceberg", [turn], FORMS, {**ROUTING, "lastAnswer": "handle"})
    assert got["args"]["source"] == {"kind": "form", "sourceId": "pdf-1"}


def test_f4_bare_it_only_fills_a_missing_source():
    assert ask_actions._that_file("save it to Iceberg", [CALL], FORMS, ROUTING)["args"]["source"]["sourceId"] == "call-1"
    assert ask_actions._that_file("save it to Iceberg", [CALL], FORMS, {**ROUTING, "lastAnswer": "handle"}) is None


@pytest.mark.parametrize("history", [
    [{"text": "q", "status": "answered", "cited": ["pdf-1", "pdf-2"]}],       # not unique
    [{"text": "q", "status": "answered", "cited": ["gone"]}],                  # not readable
    [{"text": "q", "status": "answered"}],                                     # nothing cited
])
def test_f4_no_unique_file_keeps_asking_back(history):
    assert ask_actions._that_file("save that call to Iceberg", history, FORMS, ROUTING) is None


def test_f4_a_named_file_a_group_and_a_question_are_left_to_the_router():
    for text in ("save report3 to Iceberg", "save all reports to Iceberg", "what was that call about?", "tell me about that file"):
        assert ask_actions._that_file(text, [CALL], FORMS, ROUTING) is None


def test_f4_the_route_has_a_why_text():
    assert "cited" in WHY


# ---------------------------------------------------------------- F5: a question about the data itself

@pytest.mark.parametrize("text, term", [
    ("What data do you have about customers?", "customer"),
    ("which tables do we have on the orders?", "order"),
    ("What fields are there for the credit cards?", "credit card"),
    ("What information is available about Trek?", "Trek"),
])
def test_f5_a_question_about_the_data_goes_to_the_semantic_tool(text, term):
    assert route(text, {}) == {"tool": "semantic", "args": {"term": term}}


@pytest.mark.parametrize("text", ["What data do you have?", "How many customers do you have?", "What was the data about customers in 2025?",
                                  "What is the count of customers?"])
def test_f5_other_questions_still_go_to_the_answer_path(text):
    assert route(text, {})["tool"] == "answer"
