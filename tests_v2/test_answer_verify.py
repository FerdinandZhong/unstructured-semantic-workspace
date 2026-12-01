"""The independent check of an answer (V2_ASK_VERIFY, 25 November 2026). One call reads the conditions from the original
question; code checks that each is in the plan and that no filter value comes from nowhere. One call says whether a
document passage answers the question. Off by default: no call is made."""
import json

import pytest

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import ask_verify as av
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.interpreter import ChatError
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import ADMIN, FIN, MFG, Index, plan

CUSTOMERS, REVENUE, ORDERS = "metric/customers_on_business_date", "metric/sales_line_revenue", "metric/sales_order_count"
INDIVIDUAL = {"field": "field/Customers/CustomerType", "value": "Individual"}
PRIVATE = {"field": "field/Customers/CustomerSegment", "value": "Private"}
SG = {"field": "field/Customers/CountryOfOperation", "value": "SG"}
ORDERED, TERRITORY = "field/Sales_SalesOrderHeader/OrderDate", "field/Sales_SalesOrderHeader/TerritoryID"


def read(*conditions, asks="data", measure=None, limit=None, order=None):
    return {"asks": asks, "measure": measure, "subject": None, "limit": limit, "order": order,
            "conditions": [{"text": t, "english": e} for t, e in conditions]}


class Chat:
    """Scripted replies per prompt. The reading, the matching and the passage check are separate queues."""

    def __init__(self, plans=(), reads=(), question=None, matches=(), passages=()):
        self.queues = {ap.PLAN_SYSTEM: list(plans), ap.READ_SYSTEM: list(reads), av.QUESTION_SYSTEM: list(question or ()),
                       av.MATCH_SYSTEM: list(matches), av.PASSAGE_SYSTEM: list(passages)}
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        reply = self.queues[system].pop(0) if self.queues[system] or system != av.MATCH_SYSTEM else {}
        if system == av.MATCH_SYSTEM and isinstance(reply, dict):
            reply = {"matches": {}, "unstated": [], **reply}
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)

    def of(self, system):
        return [u for s, u in self.calls if s == system]


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("V2_ASK_VERIFY", "1")


def ask(pg, dataset, question, chat, docs=None, **kw):
    ws = load_workspace(dataset)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": s, "kind": "synthetic-document"} for s in docs or {})]}
    return ap.answer(question, ws, ADMIN(dataset), database=pg, chunks=Index(docs or {}), entity_keys=EntityKeys(ws), chat=chat, **kw)


def test_off_by_default_no_call_is_made(answer_pg):
    chat = Chat([plan(measure=CUSTOMERS, filters=[PRIVATE])])
    assert ask(answer_pg, FIN, "how many private customers?", chat)["status"] == "answered"
    assert [s for s, _ in chat.calls] == [ap.PLAN_SYSTEM]


MALAYSIA = "number of individual customers in Malaysia"
MY = read(("individual", "individual"), ("in Malaysia", "Malaysia"), measure="number of customers")


def test_a_filter_value_the_question_does_not_state_is_planned_again_then_a_clarification(answer_pg, on):
    bad = plan(measure=CUSTOMERS, filters=[INDIVIDUAL, SG])
    chat = Chat([bad, bad], question=[MY], matches=[{}] * 2)
    result = ask(answer_pg, FIN, MALAYSIA, chat)
    assert result["status"] == "clarify" and "Malaysia" in result["reason"], (result["status"], result.get("conclusion"))
    assert len(chat.of(av.QUESTION_SYSTEM)) == 1 and len(chat.of(ap.PLAN_SYSTEM)) == 2
    again = chat.of(ap.PLAN_SYSTEM)[1]
    assert "Malaysia" in again.split("}")[-1] and "SG" in again.split("}")[-1], again[-300:]
    assert result["hints"] and all("without" in h["label"].lower() for h in result["hints"]), result["hints"]


def test_a_value_that_is_the_code_of_a_stated_word_is_not_an_invention(answer_pg, on):
    sgd = plan(measure="metric/casa_transaction_value", filters=[{"field": "field/CASA_Txn/Currency", "value": "SGD"}], time=["D1"])
    q = read(("in Singapore dollars", "Singapore dollars"), ("on 5 November 2026", "5 November 2026"), measure="CASA transaction value")
    chat = Chat([sgd], question=[q], matches=[{"matches": {"C1": [{"part": "F1", "value": "SGD"}]}}])
    result = ask(answer_pg, FIN, "What was the CASA transaction value in Singapore dollars on 5 November 2026?", chat)
    assert result["status"] == "answered" and result["conclusion"] == 356152.44, result.get("reason")


def test_a_condition_dropped_in_translation_is_found_in_the_original_question(answer_pg, on):
    q = read(("私人银行", "private banking"), measure="客户有多少")
    chat = Chat([plan(measure=CUSTOMERS), plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[q],
                matches=[{"matches": {"M": [{"part": "M", "value": None}]}}, {"matches": {"C1": [{"part": "F1", "value": "Private"}], "M": [{"part": "M", "value": None}]}}])
    result = ask(answer_pg, FIN, "How many customers are there?", chat, original="私人银行客户有多少？")
    assert result["status"] == "answered" and result["facts"][0]["filters"]["CustomerSegment"] == "Private", result.get("reason")
    assert json.loads(chat.of(av.QUESTION_SYSTEM)[0])["question"] == "私人银行客户有多少？"


def test_a_copy_the_question_does_not_hold_blocks_nothing(answer_pg, on):
    q = read(("private", "private"), ("in Japan", "Japan"), measure="customers")
    result = ask(answer_pg, FIN, "how many private customers?", Chat([plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[q]))
    assert result["status"] == "answered", result.get("reason")


@pytest.mark.parametrize("dataset", [FIN, MFG])
def test_a_question_that_asks_nothing_definite_is_a_clarification_before_any_plan(answer_pg, on, dataset):
    chat = Chat([], question=[read(asks="unclear")])
    result = ask(answer_pg, dataset, "What should I know about the bank today?", chat)
    assert result["status"] == "clarify" and result["hints"] and not chat.of(ap.PLAN_SYSTEM), result.get("reason")


@pytest.mark.parametrize("bad", ["not json", {"asks": "perhaps"}, {"asks": "data", "conditions": "x"}])
def test_an_unreadable_reading_of_the_question_never_answers(answer_pg, on, bad):
    result = ask(answer_pg, FIN, "how many private customers?", Chat([plan(measure=CUSTOMERS)] * 2, question=[bad, bad]))
    assert result["status"] == "refused" and result["reason"] == ap.NOT_CHECKED, result.get("conclusion")


def test_a_provider_failure_in_the_check_never_answers(answer_pg, on):
    chat = Chat([plan(measure=CUSTOMERS)], question=[ChatError("HTTP 429."), ChatError("HTTP 429.")])
    result = ask(answer_pg, FIN, "how many private customers?", chat)
    assert result["status"] == "refused" and result["refusalReason"] == "model unavailable"


@pytest.mark.parametrize("asked,text,order,size", [("best 4 products by revenue in 2024", "4", "highest", 4),
                                                   ("the two products with the least revenue in 2024", "two", "lowest", 2),
                                                   ("2024年收入最高的三个产品", "三", "highest", 3)])
def test_the_stated_size_of_a_ranking_is_the_limit(answer_pg, on, asked, text, order, size):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, group_by="field/Sales_SalesOrderDetail/ProductID", answer="text")
    q = read(*([("in 2024", "2024")] if "in 2024" in asked else []), measure="revenue" if "revenue" in asked else "收入", limit=text, order=order)
    chat = Chat([live] * 2, question=[q], matches=[{"matches": {"M": [{"part": "M", "value": None}]}}] * 2)
    result = ask(answer_pg, MFG, asked, chat)
    assert result["status"] == "answered" and len(result["groups"]["rows"]) == size, (result.get("reason"), result.get("groups"))
    assert result["groups"]["order"] == ("asc" if order == "lowest" else "desc")


def test_a_limit_the_question_does_not_hold_is_ignored(answer_pg, on):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, group_by=TERRITORY)
    chat = Chat([live], question=[read(("in 2024", "2024"), measure="revenue", limit="3", order="highest")])
    assert len(ask(answer_pg, MFG, "revenue by territory in 2024", chat)["groups"]["rows"]) == 10


NEED = {"need": "the commitment of the agent", "type": "text", "party": None, "required": True}
CALL = {"Call": "We will have to pay this commitment amount while you are investigating? The agent noted the commitment."}


@pytest.mark.parametrize("reply,status", [({"answers": True}, "answered"), ({"answers": False}, "refused"), ("no", "refused"),
                                          ({"answers": "yes"}, "refused")])
def test_a_passage_that_does_not_answer_the_question_is_refused_in_plain_words(answer_pg, on, reply, status):
    found = {"found": [{"need": 1, "clause": 1, "value": "commitment"}], "supporting": [], "summary": ""}
    chat = Chat([plan(answer="text", evidence=[NEED])], [found], [read(asks="document")], passages=[reply, reply])
    result = ask(answer_pg, FIN, "What commitment did the bank's agent give on the call?", chat, CALL)
    assert result["status"] == status, result.get("reason")
    if status == "refused":
        assert result["reason"] == ap.PASSAGE_NO and not result["citations"] and not result["facts"] and result["conclusion"] is None
    sent = json.loads(chat.of(av.PASSAGE_SYSTEM)[0])
    assert sent["question"].startswith("What commitment") and sent["passages"][0]["document"] == "Call"


def test_an_invalid_reading_is_said_in_plain_words(answer_pg):
    bad = {"found": [{"need": 1, "clause": 1, "value": "AHMAD"}], "supporting": [], "summary": ""}
    chat = Chat([plan(answer="text", evidence=[NEED])], [bad, bad])
    result = ask(answer_pg, FIN, "What commitment did the agent give?", chat, CALL)
    assert result["status"] == "refused" and "invalid" not in result["reason"] and "clause" not in result["reason"], result["reason"]
    assert "AHMAD" in result["plannerError"]


@pytest.mark.parametrize("measure,aggregate", [(None, None), ("metric/sales_ordered_units", None)])
def test_a_list_of_names_with_no_measure_counts_the_linking_rows_and_says_so(answer_pg, on, measure, aggregate):
    live = plan(measure=measure, aggregate=aggregate, filters=[{"field": TERRITORY, "value": "1"}], time=["D1"], time_field=ORDERED,
                group_by="field/Production_Product/ProductID", answer="text")
    q = read(("territory 1", "territory 1"), ("in 2023", "2023"), asks="list")
    chat = Chat([live], question=[q], matches=[{"matches": {"C1": [{"part": "F1", "value": "1"}]}}])
    result = ask(answer_pg, MFG, "show me the products inside the orders of territory 1 in 2023", chat)
    assert result["status"] == "answered" and "Sales order line ID (count)" in result["conclusion"], (result.get("reason"), result.get("conclusion"))


def test_the_original_text_and_the_earlier_request_reach_the_check(monkeypatch):
    """The check reads what the person typed and the request it follows, never only the rewrite."""
    from semantic_pipeline_v2 import ask_actions
    monkeypatch.setenv("V2_ASK_VERIFY", "1")
    assert ask_actions._verify_args("show me the products inside them", "What products are in the orders?",
                                    [{"text": "a"}, {"text": "How many?", "understood": "How many orders in territory 1?"}]) == {
        "original": "show me the products inside them", "earlier": "How many orders in territory 1?"}
    assert ask_actions._verify_args("How many?", None, []) == {"original": "How many?"}
    monkeypatch.delenv("V2_ASK_VERIFY")
    assert ask_actions._verify_args("How many?", None, []) == {}


def test_a_question_that_names_a_measure_is_never_called_unclear(answer_pg, on):
    live = plan(measure=REVENUE, time=["D1", "D2"], time_field=ORDERED, answer="boolean")
    q = read(("2024", "2024"), ("2023", "2023"), asks="unclear", measure="revenue")
    result = ask(answer_pg, MFG, "Was 2024 revenue higher than 2023?", Chat([live], question=[q]))
    assert result["status"] == "answered" and result["conclusion"].startswith("Yes."), result.get("reason")


def test_a_follow_up_whose_earlier_request_names_the_measure_is_never_called_unclear(answer_pg, on):
    live = plan(measure=ORDERS, filters=[{"field": TERRITORY, "value": "4"}, {"field": TERRITORY, "value": "6"}], time=["D1"], time_field=ORDERED)
    q = read(("territories 4 and 6", "territories 4 and 6"), ("in 2023", "2023"), asks="unclear", measure="number of orders")
    chat = Chat([live], question=[q], matches=[{"matches": {"C1": [{"part": "F1", "value": "4"}, {"part": "F2", "value": "6"}], "M": [{"part": "M", "value": None}]}}])
    result = ask(answer_pg, MFG, "Compare the orders of sales territories 4 and 6 in 2023 and say which is larger.", chat,
                 original="which of them is ahead?", earlier="How do sales territories 4 and 6 compare on number of orders in 2023?")
    assert result["status"] == "answered" and "759" in result["conclusion"], result.get("reason")


def test_a_document_that_never_states_the_questions_own_word_does_not_answer_with_the_check_on(answer_pg, on):
    docs = {"review": "This report documents the review of customer AHMAD BIN OSMAN reported as suspicious.", "form": "Reported by the casino operator."}
    need = {"need": "name of the suspicious customer", "type": "text", "party": None, "required": True}
    chat = Chat([plan(answer="text", evidence=[need])], [{"found": [{"need": 1, "clause": 1, "value": "AHMAD BIN OSMAN"}], "supporting": [], "summary": ""}] * 2,
                [read(asks="document")], passages=[{"answers": True}])
    result = ask(answer_pg, FIN, "Which customer did the casino report as suspicious?", chat, docs)
    assert result["status"] != "answered", result.get("conclusion")


def test_a_refused_passage_keeps_no_note_about_it(answer_pg, on):
    found = {"found": [{"need": 1, "clause": 1, "value": "the next steps are clearly communicated"}], "supporting": [], "summary": ""}
    chat = Chat([plan(answer="text", evidence=[NEED])], [found], [read(asks="document")], passages=[{"answers": False}])
    result = ask(answer_pg, FIN, "What did the agent promise?", chat, {"Call": "I'll make sure the next steps are clearly communicated."})
    assert result["status"] == "refused" and not result.get("caveats"), result.get("caveats")


def test_a_word_the_reading_hid_in_the_measure_is_still_checked(answer_pg, on):
    q = read(("individual", "individual"), measure="number of individual customers in Malaysia")
    bad = plan(measure=CUSTOMERS, filters=[INDIVIDUAL, SG])
    chat = Chat([bad, bad], question=[q], matches=[{"matches": {"M": [{"part": "M", "value": None}]}, "unstated": ["in Malaysia"]}] * 2)
    result = ask(answer_pg, FIN, MALAYSIA, chat)
    assert result["status"] == "clarify" and "malaysia" in result["reason"].lower(), (result["status"], result.get("conclusion"))
    assert json.loads(chat.of(av.MATCH_SYSTEM)[0])["listed"]["Customer segment"], "the check sees what the condition could have been"


def test_words_the_check_makes_up_or_that_a_part_states_block_nothing(answer_pg, on):
    chat = Chat([plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[read(("private", "private"), measure="customers")],
                matches=[{"unstated": ["in Japan", "private"]}])
    result = ask(answer_pg, FIN, "how many private customers?", chat)
    assert result["status"] == "answered", result.get("reason")


def test_a_filter_the_chinese_question_states_is_no_invention(answer_pg, on):
    q = read(measure="私人银行客户")
    chat = Chat([plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[q], matches=[{"matches": {"M": [{"part": "M", "value": None}, {"part": "F1", "value": "Private"}]}}])
    result = ask(answer_pg, FIN, "私人银行客户有多少？", chat)
    assert result["status"] == "answered", result.get("reason")


@pytest.mark.parametrize("asked,q", [
    ("Show the 3 best-selling products by revenue in 2023", read(("in 2023", "2023"), asks="list", limit="3", order="highest")),
    ("revenue of the products in 2023", read(("in 2023", "2023"), asks="list"))])
def test_a_list_never_replaces_a_measure_the_question_names_or_a_ranking(answer_pg, on, asked, q):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, group_by="field/Sales_SalesOrderDetail/ProductID", answer="text")
    result = ask(answer_pg, MFG, asked, Chat([live] * 2, question=[q]))
    assert result["status"] == "answered" and result["facts"][0]["definition"].endswith(REVENUE), result.get("conclusion")


def test_the_check_uses_its_own_model(answer_pg, on, monkeypatch):
    class Two(Chat):
        model = "mistral-small-latest"

        def with_model(self, name):
            self.named = name
            return self
    chat = Two([plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[read(("private", "private"), measure="customers")])
    assert ask(answer_pg, FIN, "how many private customers?", chat)["status"] == "answered" and chat.named == av.MODEL


def test_the_period_code_wrote_out_states_its_words(answer_pg, on):
    live = plan(measure=REVENUE, time=["D1", "D2"], time_field=ORDERED)
    q = read(("versus", "versus"), ("the year before", "the year before"), ("2023", "2023"), measure="revenue")
    result = ask(answer_pg, MFG, "Compare the revenue in 2023 versus the year before.", Chat([live], question=[q]))
    assert result["status"] == "answered", result.get("reason")


def test_words_inside_a_condition_that_is_stated_are_not_unstated(answer_pg, on):
    q = read(("私人银行", "private banking"), measure="客户")
    chat = Chat([plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[q],
                matches=[{"matches": {"C1": [{"part": "F1", "value": "Private"}], "M": [{"part": "M", "value": None}]}, "unstated": ["私人"]}])
    assert ask(answer_pg, FIN, "私人银行客户有多少？", chat)["status"] == "answered"


def test_the_passage_check_sees_what_the_document_states_about_the_questions_words(answer_pg, on):
    doc = {"form": "The filing was made by the casino operator of the resort. " + "Filler sentence about nothing. " * 80
                   + "The customer name on the filing is GREAT GAMBLER."}
    need = {"need": "customer name on the filing", "type": "text", "party": None, "required": True}
    chat = Chat([plan(answer="text", evidence=[need])], [{"found": [{"need": 1, "clause": 1, "value": "GREAT GAMBLER"}], "supporting": [], "summary": ""},
                                                         {"found": [{"need": 1, "clause": 2, "value": "GREAT GAMBLER"}], "supporting": [], "summary": ""}],
                [read(asks="document")], passages=[{"answers": True}])
    ask(answer_pg, FIN, "customer name on the filing of the casino operator", chat, doc)
    assert any("casino operator of the resort" in x for x in json.loads(chat.of(av.PASSAGE_SYSTEM)[0])["passages"][0]["document_states"])


def test_what_a_question_word_asks_for_is_no_restriction(answer_pg, on):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY, order="desc", limit=1)
    q = read(("2023年", "2023"), measure="订单", order="highest")
    chat = Chat([live], question=[q], matches=[{"matches": {"M": [{"part": "M", "value": None}]}, "unstated": ["哪个销售区域"]}])
    assert ask(answer_pg, MFG, "2023年哪个销售区域的订单最多？", chat)["conclusion"] == "9: 889"


def test_a_form_without_sentences_still_shows_the_check_the_words_around(answer_pg, on):
    doc = {"form": 'customer.Name = "GREAT GAMBLER" ' + 'x.y[1] = "N" ' * 120 + 'RefNum[1] = "MBS_CASINO_1" ' + 'x.y[1] = "N" ' * 60}
    need = {"need": "customer name", "type": "text", "party": None, "required": True}
    chat = Chat([plan(answer="text", evidence=[need])], [{"found": [{"need": 1, "clause": 1, "value": "GREAT GAMBLER"}], "supporting": [], "summary": ""}],
                [read(asks="document")], passages=[{"answers": True}])
    ask(answer_pg, FIN, "customer name reported by the casino", chat, doc)
    assert any("MBS_CASINO_1" in x for x in json.loads(chat.of(av.PASSAGE_SYSTEM)[0])["passages"][0]["document_states"])


# ---------------------------------------------------------------- the controller's fourth set (25 November 2026)

def test_a_condition_matched_to_a_filter_must_name_that_filters_value(answer_pg, on):
    """日本有多少客户？ ran with CountryOfOperation = SG: the check matched Japan to the SG filter. A match now carries the
    value the condition asks for in that part's terms, and code compares it with the filter's value."""
    bad = plan(measure=CUSTOMERS, filters=[SG])
    q = read(("日本", "Japan"), measure="客户")
    said = {"matches": {"C1": [{"part": "F1", "value": "JP"}], "M": [{"part": "M", "value": None}]}}
    chat = Chat([bad, bad], question=[q], matches=[said, said])
    result = ask(answer_pg, FIN, "日本有多少客户？", chat)
    assert result["status"] == "clarify" and "日本" in result["reason"], (result["status"], result.get("conclusion"))


def test_a_value_the_condition_asks_for_in_the_filters_terms_states_it(answer_pg, on):
    q = read(("私人银行", "private banking"), measure="客户")
    said = {"matches": {"C1": [{"part": "F1", "value": "private"}], "M": [{"part": "M", "value": None}]}}
    result = ask(answer_pg, FIN, "私人银行客户有多少？", Chat([plan(measure=CUSTOMERS, filters=[PRIVATE])], question=[q], matches=[said]))
    assert result["status"] == "answered" and result["conclusion"] == 9, result.get("reason")


@pytest.mark.parametrize("limit", [3, "3", "three", "三"])
@pytest.mark.parametrize("asked", ["the three sales territories with the fewest orders in 2024", "2024年订单最少的三个销售区域是哪些？"])
def test_the_lowest_three_are_three_rows_lowest_first_and_said_so(answer_pg, on, asked, limit):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY, answer="text", order="desc", limit=1)
    chat = Chat([live], question=[read(("in 2024", "2024") if "in 2024" in asked else ("2024年", "2024"), measure="orders", limit=limit, order="lowest")])
    result = ask(answer_pg, MFG, asked, chat)
    rows = [(r["label"], r["value"]) for r in result["groups"]["rows"]]
    assert rows == [("2", 138), ("3", 151), ("5", 180)], rows
    assert result["conclusion"].startswith("2: 138") and "Highest" not in result["conclusion"], result["conclusion"]


def test_a_limit_the_text_does_not_state_in_any_form_is_ignored(answer_pg, on):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY)
    chat = Chat([live], question=[read(("in 2024", "2024"), measure="orders", limit=4, order=None)])
    assert len(ask(answer_pg, MFG, "orders per territory in 2024", chat)["groups"]["rows"]) == 10


def test_a_list_the_check_reads_is_never_planned_as_a_document_value(answer_pg, on):
    """"what did those orders contain?" read as "List the contents of all orders from sales territory 9 in 2023": the noun
    names no table, so the word rule missed it; the check's own reading (a list) sends the document plan back."""
    doc = plan(filters=[{"field": TERRITORY, "value": "9"}], time=["D1"], time_field=ORDERED, answer="text",
               evidence=[{"need": "list of products ordered in each sales order", "type": "text", "party": None, "required": True}])
    grouped = plan(filters=[{"field": TERRITORY, "value": "9"}], time=["D1"], time_field=ORDERED, group_by="field/Production_Product/ProductID", answer="text")
    q = read(("territory 9", "territory 9"), ("in 2023", "2023"), asks="list")
    chat = Chat([doc, grouped], question=[q])
    result = ask(answer_pg, MFG, "List the contents of all orders from sales territory 9 in 2023.", chat, original="what did those orders contain?",
                 earlier="How many orders did sales territory 9 have in 2023?")
    assert result["status"] == "answered" and result["conclusion"].startswith("Sales order line ID (count). Groups by Product"), result.get("reason")
    assert "list" in chat.of(ap.PLAN_SYSTEM)[1].split("}")[-1]


def test_an_unstated_word_counts_only_where_the_reading_put_a_condition_or_the_measure(answer_pg, on):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY, answer="text")
    q = read(("2024年", "2024"), measure="订单", limit="三", order="lowest")
    chat = Chat([live], question=[q], matches=[{"matches": {"M": [{"part": "M", "value": None}]}, "unstated": ["最少的", "三个", "销售区域"]}])
    result = ask(answer_pg, MFG, "2024年订单最少的三个销售区域是哪些？", chat)
    assert [r["label"] for r in result["groups"]["rows"]] == ["2", "3", "5"], result.get("reason")
