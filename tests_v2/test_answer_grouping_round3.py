"""Round 3 (24 November 2026): stability. Five live runs of the same question on port 8298 gave different replies; the
plans below are the raw shapes those runs returned (fake model, real SQL). Code reads the question's own words before
an inconsistent plan, and an inconsistent "answered" becomes a clarification or a refusal."""
import json

import pytest

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import ui_lang
from test_answer_plan import FIN, MFG, CASA, Index, Script, plan, run

ORDERS, REVENUE = "metric/sales_order_count", "metric/sales_line_revenue"
TERRITORY = "field/Sales_SalesOrderHeader/TerritoryID"
ORDERED = "field/Sales_SalesOrderHeader/OrderDate"


def raw(**kw):
    """A raw plan as the live planner wrote it (keys it may leave out are filled by validation)."""
    return json.dumps(kw)


# ---------------------------------------------------------------- A: a comparison whose sides hold no rows

def test_a_a_comparison_whose_side_has_no_rows_is_refused_naming_that_side(answer_pg):
    live = plan(measure=CASA, entities=["E1", "E2"], filters=[{"field": "field/CASA_Txn/Currency", "value": "EUR"}], time=["D1"],
                time_field="field/CASA_Txn/BusinessDate", answer="boolean")
    asked = "Compare the CASA transaction value of customer CUST00001 and customer CUST00002 in EUR on 6 November 2026 and state which is larger."
    result = run(answer_pg, FIN, asked, Script([live]))
    assert result["status"] == "refused", (result["status"], result.get("conclusion"))
    assert "CUST00001" in result["reason"] and "cannot be compared" in result["reason"], result["reason"]


def test_a_two_records_of_the_grouping_key_are_compared_not_counted_by_a_condition(answer_pg):
    live = plan(measure=CASA, entities=["E1", "E2"], filters=[{"field": "field/CASA_Txn/Currency", "value": "EUR"}], time=["D1"],
                time_field="field/CASA_Txn/BusinessDate", group_by="field/Customers/CustomerID", answer="boolean",
                compare={"op": ">", "left": "fact", "right": "fact"})
    asked = "Compare the CASA transaction value of customer CUST00001 and customer CUST00002 in EUR on 6 November 2026 and state which is larger."
    result = run(answer_pg, FIN, asked, Script([live]))
    assert result["status"] == "refused" and "cannot be compared" in result["reason"], result.get("reason")


# ---------------------------------------------------------------- B: a list of plural things is never one value

def test_b_a_grouping_with_no_measure_counts_the_rows_that_link_the_groups(answer_pg):
    need = {"need": "List of products included in orders placed in 2023 in sales territory 4", "type": "text", "party": None, "required": True}
    live = plan(filters=[{"field": TERRITORY, "value": "4"}], time=["D1"], time_field=ORDERED, group_by="field/Production_Product/ProductID",
                answer="text", evidence=[need])
    asked = "List the products included in the orders placed in 2023 in sales territory 4."
    result = run(answer_pg, MFG, asked, Script([live]))
    assert result["status"] == "answered", result.get("reason")
    assert len(result["groups"]["rows"]) > 1 and "(" in result["groups"]["rows"][0]["label"]


def test_b_which_plural_things_answered_by_one_document_value_is_refused(answer_pg):
    need = {"need": "the products in those orders", "type": "text", "party": None, "required": True}
    docs = {"memo": "Order summary. The orders placed in territory 4 included the Touring-1000 Yellow, 46."}
    chat = Script([plan(evidence=[need], answer="text")],
                  [{"found": [{"need": 1, "clause": 1, "value": "Touring-1000 Yellow, 46"}], "supporting": [], "summary": ""}])
    result = run(answer_pg, MFG, "which products were in those orders?", chat, docs=docs)
    assert result["status"] == "refused" and "list" in result["reason"].lower(), (result["status"], result.get("conclusion"))


# ---------------------------------------------------------------- C: a comparison read as one value

def test_c_a_question_that_compares_is_never_answered_with_one_value(answer_pg):
    live = plan(measure=REVENUE, filters=[{"field": TERRITORY, "value": "4"}], time=["D1"], time_field=ORDERED)
    result = run(answer_pg, MFG, "how does the revenue of sales territory 4 compare with 2023?", Script([live]))
    assert result["status"] == "clarify", (result["status"], result.get("conclusion"))


class Rewriter:
    """The standalone rewrite: the first reply drops the comparison, the second keeps it."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, system, user):
        self.calls.append(json.loads(user))
        return json.dumps(self.replies.pop(0))


def test_c_a_rewrite_that_drops_the_comparison_is_asked_again_with_the_reason():
    history = [{"text": "What was the revenue in 2024?", "status": "answered"},
               {"text": "and in sales territory 4 only?", "status": "answered",
                "understood": "Show the revenue in 2024 for sales territory 4."}]
    chat = Rewriter({"english": None, "standalone": "Show the revenue in 2023 for sales territory 4."},
                    {"english": None, "standalone": "Compare the revenue in 2024 for sales territory 4 with the revenue in 2023."})
    out = ui_lang.standalone(chat, "how does that compare with 2023?", history)
    assert out["standalone"].startswith("Compare") and len(chat.calls) == 2 and "keep_the_comparison" in chat.calls[1]
    again = Rewriter({"english": None, "standalone": "Show the revenue in 2023 for sales territory 4."},
                     {"english": None, "standalone": "Show the revenue in 2023 for sales territory 4."})
    # asked twice and still one value: the request is read with the turn it compares with, never as one value
    composed = ui_lang.standalone(again, "how does that compare with 2023?", history)["standalone"]
    assert composed == "Show the revenue in 2024 for sales territory 4. how does that compare with 2023?", composed


# ---------------------------------------------------------------- D: filters on the grouping field in shapes validation rejects

@pytest.mark.parametrize("filters", [
    [{"field": "Sales_SalesOrderHeader.TerritoryID", "op": "in", "value": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]}],
    [{"field": "Sales_SalesOrderHeader.TerritoryID", "op": None, "value": None},
     {"field": "Sales_SalesOrderHeader.OrderDate", "op": "between", "value": ["2024-01-01", "2024-12-31"]}]])
def test_d_filters_on_the_grouping_field_are_its_groups_whatever_their_shape(answer_pg, filters):
    live = raw(measure=ORDERS, aggregate=None, entities=[], filters=filters, time=["D1"], time_field="Sales_SalesOrderHeader.OrderDate",
               group_by="Sales_SalesOrderHeader.TerritoryID", answer="number", document=None, evidence=[],
               compare={"op": "min", "left": "fact", "right": None}, parties=[], unsupported=None)
    result = run(answer_pg, MFG, "Which sales territory had the fewest orders in 2024?", Script([live]))
    assert result["status"] == "answered" and result["conclusion"].startswith("2: "), (result["status"], result.get("reason"))


# ---------------------------------------------------------------- E, F: the question's words, whatever the plan

def test_e_records_with_no_rows_are_refused_before_any_plan(answer_pg):
    chat = Script([])          # no plan is asked for
    result = run(answer_pg, MFG, "How many products have never been ordered?", chat)
    assert result["status"] == "refused" and "no matching rows" in result["reason"] and not chat.calls


def test_f_a_count_by_each_records_own_count_is_refused_before_any_plan(answer_pg):
    chat = Script([])
    result = run(answer_pg, FIN, "How many customers have more than one account?", chat)
    assert result["status"] == "refused" and "condition on their own count" in result["reason"] and not chat.calls


# ---------------------------------------------------------------- H: one wording for "why"

WHY = "Why did revenue drop in 2025?"


@pytest.mark.parametrize("live", [
    plan(measure=REVENUE, time=["D1"], answer="number", unsupported="a causal explanation (why) for a change in revenue"),
    plan(measure=REVENUE, time=["D1"], answer="number",
         evidence=[{"need": "Reason for revenue drop in 2025", "type": "text", "party": None, "required": True}],
         compare={"op": "<", "left": "fact", "right": "V1"})])
def test_h_why_is_refused_with_one_wording(answer_pg, live):
    result = run(answer_pg, MFG, WHY, Script([live], [{"found": [{"need": 1, "clause": None, "value": None}], "supporting": [], "summary": ""}]))
    assert result["status"] == "refused" and result["reason"] == ap.WHY_UNSTATED, result.get("reason")


# ---------------------------------------------------------------- I: a promise is not a date

CALL = {"call": "Agent: I'll make sure the next steps and any payment obligations are clearly communicated to you. "
                "Customer: What's the exact transaction date as shown on your statement? 3Rd November 2026."}


class DateReader(Script):
    """The reader that copies the date span from the clause holding it, every time it is asked."""

    def complete(self, system, user):
        if system == ap.PLAN_SYSTEM:
            return super().complete(system, user)
        self.calls.append((system, user))
        clauses = json.loads(user.split("\nYour reply was rejected")[0])["CLAUSES"]
        n = next(c["n"] for c in clauses if "3Rd November 2026" in c["text"])
        return json.dumps({"found": [{"need": 1, "clause": n, "value": "3Rd November 2026"}], "supporting": [], "summary": ""})


def test_i_a_date_is_not_what_was_promised(answer_pg):
    need = {"need": "What the agent promised on the call", "type": "text", "party": None, "required": True}
    chat = DateReader([plan(evidence=[need], answer="text")])
    result = run(answer_pg, FIN, "What did the agent promise on the call of 6 November 2026?", chat, docs=CALL)
    assert result["status"] != "answered", result.get("conclusion")
    assert len(chat.calls) == 3 and "date" in chat.calls[2][1].split("rejected", 1)[-1]          # asked again with the reason


# ---------------------------------------------------------------- the second live measurement (five runs after the first fix)

def test_a_a_rewrite_of_the_two_that_names_neither_record_is_asked_again():
    history = [{"text": "What was the CASA transaction value of customer CUST00001 in EUR on 6 November 2026?", "status": "refused"},
               {"text": "and for CUST00002?", "status": "refused",
                "understood": "What was the CASA transaction value of customer CUST00002 in EUR on 6 November 2026?"}]
    chat = Rewriter({"english": None, "standalone": "Which of the two CASA transaction values is larger?"},
                    {"english": None, "standalone": "Which is larger: the CASA transaction value of customer CUST00001 or of "
                                                    "customer CUST00002 in EUR on 6 November 2026?"})
    out = ui_lang.standalone(chat, "which of the two is larger?", history)
    assert "CUST00001" in out["standalone"] and "CUST00002" in out["standalone"] and "name_both" in chat.calls[1]


def test_a_which_of_the_two_answered_with_one_value_is_a_clarification(answer_pg):
    live = plan(measure=CASA, filters=[{"field": "field/CASA_Txn/Currency", "value": "SGD"}], time_field="field/CASA_Txn/TransactionDate")
    result = run(answer_pg, FIN, "Which of the two CASA transaction values is larger?", Script([live]))
    assert result["status"] == "clarify", (result["status"], result.get("conclusion"))


def test_d_fewest_written_as_a_comparison_of_fact_is_the_ranking_not_a_group_condition(answer_pg):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY, compare={"op": "<", "left": "fact", "right": "fact"})
    result = run(answer_pg, MFG, "Which sales territory had the fewest orders in 2024?", Script([live]))
    assert result["status"] == "answered" and result["conclusion"].startswith("2: "), (result["status"], result.get("reason"))


G = "which customer has the most transaction amount?"


@pytest.mark.parametrize("note", [
    "customer with the most transaction amount cannot be identified without a date or period",
    "customer with the most transaction amount (needs a single customer identified, not a group-by)"])
def test_g_a_doubt_about_its_own_grouping_does_not_refuse_a_ranking_the_definitions_cover(answer_pg, note):
    live = plan(measure=CASA, group_by="field/CASA_Txn/CustomerID", time_field="field/CASA_Txn/TransactionDate", unsupported=note)
    result = run(answer_pg, FIN, G, Script([live]))
    assert result["status"] == "clarify" and "currency" in result["reason"], (result["status"], result.get("reason"))


def test_g_a_ranking_of_something_no_definition_names_is_still_refused(answer_pg):
    live = plan(measure=CASA, group_by="field/CASA_Txn/CustomerID", unsupported="a CASA balance (no field records a balance)")
    result = run(answer_pg, FIN, "Which customer has the highest CASA balance?", Script([live]))
    assert result["status"] == "refused", (result["status"], result.get("reason"))


def test_h_why_with_a_document_need_and_an_unsupported_note_has_the_one_wording(answer_pg):
    need = {"need": "Reason for the revenue change in 2025", "type": "text", "party": None, "required": True}
    live = plan(measure=REVENUE, time=["D1"], evidence=[need], unsupported="A causal explanation of a revenue change")
    result = run(answer_pg, MFG, WHY, Script([live]))
    assert result["status"] == "refused" and result["reason"] == ap.WHY_UNSTATED, result.get("reason")


class SentenceReader(DateReader):
    def complete(self, system, user):
        if system == ap.PLAN_SYSTEM:
            return Script.complete(self, system, user)
        self.calls.append((system, user))
        clauses = json.loads(user.split("\nYour reply was rejected")[0])["CLAUSES"]
        n = next(c["n"] for c in clauses if "The transaction date is 3rd November 2026." in c["text"])
        return json.dumps({"found": [{"need": 1, "clause": n, "value": "The transaction date is 3rd November 2026."}],
                           "supporting": [], "summary": ""})


def test_i_a_sentence_that_only_dates_something_is_not_what_was_promised(answer_pg):
    docs = {"call": "Agent: I'll make sure the next steps are clearly communicated to you. The transaction date is 3rd November 2026."}
    need = {"need": "What the agent promised on the call", "type": "text", "party": None, "required": True}
    chat = SentenceReader([plan(evidence=[need], answer="text")])
    result = run(answer_pg, FIN, "What did the agent promise on the call of 6 November 2026?", chat, docs=docs)
    assert result["status"] != "answered", result.get("conclusion")


# ---------------------------------------------------------------- the third live measurement

def test_c_a_comparison_of_two_stated_periods_planned_with_one_reads_both(answer_pg):
    live = plan(measure=REVENUE, filters=[{"field": TERRITORY, "value": "4"}], time=["D1"], time_field=ORDERED)
    asked = "Compare the revenue in 2024 for sales territory 4 with the revenue in 2023 for sales territory 4."
    result = run(answer_pg, MFG, asked, Script([live]))
    assert result["status"] == "answered" and result["comparison"]["op"] == "change", (result["status"], result.get("reason"))
    assert [c["label"] for c in (result["comparison"]["left"], result["comparison"]["right"])] == ["2023", "2024"]


class PromiseReader(Script):
    """The reader that copies the first offered clause that states a commitment; it fails when none is offered."""

    def complete(self, system, user):
        if system == ap.PLAN_SYSTEM:
            return super().complete(system, user)
        self.calls.append((system, user))
        clauses = json.loads(user.split("\\nYour reply was rejected")[0])["CLAUSES"]
        self.offered = [c["text"] for c in clauses]
        c = next(c for c in clauses if "make sure" in c["text"])
        return json.dumps({"found": [{"need": 1, "clause": c["n"], "value": c["text"]}], "supporting": [], "summary": ""})


LONG_CALL = {"call": " ".join([
    "Agent: Thank you for calling about the card transaction of 6 November 2026 on your account statement.",
    "Customer: The transaction on 6 November 2026 is not mine and the call is about that amount.",
    "Agent: What's the exact transaction date as shown on your statement for the call of 6 November 2026?",
    "Customer: 3rd November 2026.",
    "Customer: We will have to pay this amount while you're investigating, will we?",
    "Agent: I'll make sure the next steps and any payment obligations are clearly communicated to you."])}


def test_i_when_the_question_asks_what_was_promised_the_clauses_that_commit_are_offered_first(answer_pg):
    need = {"need": "What the agent promised on the call", "type": "text", "party": None, "required": True}
    chat = PromiseReader([plan(evidence=[need], answer="text")])
    result = run(answer_pg, FIN, "What did the agent promise on the call of 6 November 2026?", chat, docs=LONG_CALL)
    assert "make sure" in chat.offered[0], chat.offered[:3]
    assert result["status"] == "answered" and "make sure" in result["conclusion"]


def test_c_a_number_the_plan_uses_as_a_condition_is_not_a_value_to_compare_with(answer_pg):
    live = plan(measure=REVENUE, filters=[{"field": TERRITORY, "value": "4"}], time=["D2"], time_field=ORDERED,
                compare={"op": "difference", "left": "fact", "right": "N1"})
    asked = "Compare the revenue in 2024 in sales territory 4 only with the revenue in 2023 in sales territory 4 only."
    result = run(answer_pg, MFG, asked, Script([live]))
    assert result["status"] == "answered" and result["comparison"]["op"] == "change", (result["status"], result.get("comparison"))


def test_orders_planned_as_ordered_units_are_counted_when_the_question_never_names_units(answer_pg):
    live = plan(measure="metric/sales_ordered_units", time=["D1"], time_field=ORDERED,
                filters=[{"field": TERRITORY, "value": "4"}, {"field": TERRITORY, "value": "9"}])
    result = run(answer_pg, MFG, "Compare the orders of sales territory 4 and sales territory 9 in 2023", Script([live]))
    assert result["status"] == "answered" and [f["value"] for f in result["facts"]] == [759, 889], result.get("facts")
    units = run(answer_pg, MFG, "Compare the units ordered in sales territory 4 and sales territory 9 in 2023", Script([live]))
    assert units["facts"][0]["definition"].endswith("sales_ordered_units")       # units named: the plan's measure stays
