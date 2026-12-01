"""Round 2 of grouped and two-value answers (24 November 2026): the plan shapes the REAL planner returned on port 8298.

Scripted plans in test_answer_grouping.py hid these: the live planner writes a comparison of two parts into `compare`
(fact against an id it was not offered, fact against fact, an op that is not allowed), groups by the field whose two
values it also lists as filters, and asks "why" with a figure beside a document need. Every plan below is the live
reply's shape (fake model); the SQL is real."""
import json

import pytest

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import ask_actions
from semantic_pipeline_v2.metric_sql import _list_metric_defs
from test_answer_plan import FIN, MFG, Script, plan, run

REVENUE, ORDERS = "metric/sales_line_revenue", "metric/sales_order_count"
TERRITORY = "field/Sales_SalesOrderHeader/TerritoryID"
ORDERED = "field/Sales_SalesOrderHeader/OrderDate"
PRODUCT_ID = "field/Sales_SalesOrderDetail/ProductID"


def answered(result):
    assert result["status"] == "answered", (result["status"], result.get("reason"))
    return result


def orders(pg, territory):
    return answered(run(pg, MFG, f"How many orders were placed in sales territory {territory} in 2023?",
                        Script([plan(measure=ORDERS, time=["D1"], filters=[{"field": TERRITORY, "value": str(territory)}])])))["conclusion"]


def revenue(pg, year):
    return answered(run(pg, MFG, f"What was the revenue in {year}?", Script([plan(measure=REVENUE, time=["D1"])])))["conclusion"]


# ---------------------------------------------------------------- W1 two territories: never a total of all of them

def test_w1_two_values_of_the_grouping_field_are_compared_not_grouped(answer_pg):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY,
                filters=[{"field": TERRITORY, "value": "4"}, {"field": TERRITORY, "value": "9"}],
                compare={"op": "difference", "left": "fact", "right": "N1"})
    result = answered(run(answer_pg, MFG, "Compare the orders of sales territory 4 and sales territory 9 in 2023", Script([live])))
    four, nine = orders(answer_pg, 4), orders(answer_pg, 9)
    assert [f["value"] for f in result["facts"]] == [four, nine]
    assert result["comparison"]["op"] == "change" and result["comparison"]["difference"] == nine - four


def test_w1_a_comparison_with_two_periods_and_fact_against_fact_is_the_change(answer_pg):
    live = plan(measure=REVENUE, time=["D1", "D2"], time_field=ORDERED, filters=[{"field": TERRITORY, "value": "4"}],
                compare={"op": "difference", "left": "fact", "right": "fact"})
    result = answered(run(answer_pg, MFG, "How does the revenue in 2024 for sales territory 4 compare with 2023?", Script([live])))
    assert len(result["facts"]) == 2 and result["comparison"]["op"] == "change"


# ---------------------------------------------------------------- W2 a "why" question is not a figure

def test_w2_why_is_never_answered_with_the_figure_alone(answer_pg):
    need = {"need": "Reason for revenue drop in 2025", "type": "text", "party": None, "required": True}
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, evidence=[need])
    result = run(answer_pg, MFG, "Why did revenue drop in 2025?", Script([live], [{"found": [], "supporting": [], "summary": ""}]))
    assert result["status"] == "refused", (result["status"], result.get("conclusion"))
    assert "why" in result["reason"].lower() or "reason" in result["reason"].lower(), result["reason"]


def test_w2_why_with_no_document_need_is_refused_plainly(answer_pg):
    result = run(answer_pg, MFG, "Why did revenue drop in 2025?", Script([plan(measure=REVENUE, time=["D1"], time_field=ORDERED)]))
    assert result["status"] == "refused" and "why" in result["reason"].lower(), result.get("reason")


# ---------------------------------------------------------------- W5 a breakdown says something

def test_w5_a_breakdown_has_a_readable_conclusion_and_no_null_fact(answer_pg):
    live = plan(measure="metric/casa_transaction_count", time=["D1"], group_by="field/CASA_Txn/Currency")
    result = answered(run(answer_pg, FIN, "Show the CASA transaction count by currency on 6 November 2026", Script([live])))
    rows = result["groups"]["rows"]
    total = sum(r["value"] for r in rows)
    assert isinstance(result["conclusion"], str) and str(len(rows)) in result["conclusion"] and str(total) in result["conclusion"]
    assert result["facts"][0]["value"] == total


def test_w5_a_trend_has_a_readable_conclusion(answer_pg):
    result = answered(run(answer_pg, MFG, "How did revenue change month by month in 2024?",
                          Script([plan(measure=REVENUE, time=["D1"], time_field=ORDERED)])))
    assert isinstance(result["conclusion"], str) and "12" in result["conclusion"] and result["facts"][0]["value"] is not None


# ---------------------------------------------------------------- W6 Chinese ranking words, W7 names beside ids

def test_w6_chinese_top_n_is_read_and_w7_products_show_their_names(answer_pg):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, group_by=PRODUCT_ID, answer="text")
    result = answered(run(answer_pg, MFG, "2024年收入最高的5个产品是哪些？", Script([live])))
    rows = result["groups"]["rows"]
    assert len(rows) == 5 and result["groups"]["order"] == "desc"
    assert [r["value"] for r in rows] == sorted((r["value"] for r in rows), reverse=True)
    top = rows[0]["label"]
    assert top.endswith(")") and "(" in top and not top.startswith("("), top      # "Mountain-200 Black, 38 (782)"
    assert result["conclusion"].startswith(top)


def test_w6_chinese_fewest_is_ascending(answer_pg):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY)
    result = answered(run(answer_pg, MFG, "2024年哪个销售区域的订单最少？", Script([live])))
    assert result["groups"]["order"] == "asc" and len(result["groups"]["rows"]) == 1


# ---------------------------------------------------------------- L1 the anchor of "last year", L2 "that call"

def test_l1_the_anchor_of_a_metric_dated_by_its_own_column(answer_pg):
    count = next(d["id"] for d in _list_metric_defs(answer_pg, MFG) if d["id"].endswith(ORDERS))
    assert ask_actions._latest_date(answer_pg, MFG, [count]) is not None


def test_l2_that_call_is_the_one_recording_the_chat_cited():
    forms = [{"id": "fs:source:cleaned_audio", "title": "customer-call.m4a", "kind": "audio"},
             {"id": "fs:source:FIN-005", "title": "Relationship manager call note", "kind": "synthetic-document"}]
    history = [{"text": "What amount did the customer dispute on the call?", "cited": ["fs:source:cleaned_audio"]},
               {"text": "what did the agent promise?", "cited": ["fs:source:FIN-005"]}]
    routing = {"lastAnswer": None, "lastForm": None, "forms": forms}
    chosen = ask_actions._that_file("save that call to Iceberg", history, forms, routing)
    assert chosen and chosen["args"]["source"] == {"kind": "call", "sourceId": "fs:source:cleaned_audio"}, chosen


# ---------------------------------------------------------------- live plan shapes that failed validation

def test_a_condition_on_each_groups_own_count_is_refused_plainly(answer_pg):
    live = {"measure": "field/Accounts/CustomerID", "aggregate": "count", "entities": None,
            "filters": [{"field": "field/Accounts/Status", "value": "Active"}], "time": None, "time_field": None,
            "group_by": "field/Accounts/CustomerID", "answer": "number", "document": None, "evidence": [],
            "compare": {"op": ">", "left": "fact", "right": 1}, "parties": [], "unsupported": None}
    result = run(answer_pg, FIN, "How many customers have more than one account?", Script([live]))
    assert result["status"] == "refused" and result["refusalReason"] == "no supported answer", result.get("reason")
    assert "condition on their own count" in result["reason"]


def test_a_ranking_written_as_a_compare_op_is_the_order(answer_pg):
    live = plan(measure=ORDERS, time=["D1"], time_field=ORDERED, group_by=TERRITORY, compare={"op": "min", "left": "fact", "right": "fact"})
    result = answered(run(answer_pg, MFG, "Which sales territory had the fewest orders in 2024?", Script([live])))
    assert result["groups"]["order"] == "asc" and len(result["groups"]["rows"]) == 1


def test_a_growth_written_against_an_id_not_offered_is_the_change_of_the_two_periods(answer_pg):
    live = plan(measure=REVENUE, time=["D1", "D2"], time_field=ORDERED, answer="boolean", compare={"op": ">", "left": "fact", "right": "N1"})
    result = answered(run(answer_pg, MFG, "Did revenue grow from 2023 to 2024?", Script([live])))
    assert result["comparison"]["value"] is (revenue(answer_pg, 2024) > revenue(answer_pg, 2023))   # round 5: the conclusion says by how much
    assert "higher than" in result["conclusion"]


def test_a_share_written_as_a_ratio_op_is_the_share(answer_pg):
    live = plan(measure=REVENUE, time=["D1"], time_field=ORDERED, filters=[{"field": TERRITORY, "value": "4"}],
                compare={"op": "ratio", "left": "fact", "right": "fact"})
    result = answered(run(answer_pg, MFG, "What share of 2024 revenue came from sales territory 4?", Script([live])))
    assert result["comparison"]["op"] == "share" and 0 < result["conclusion"] < 100


def test_an_average_compared_with_an_id_not_offered_is_not_answered_as_the_total(answer_pg):
    live = plan(measure=REVENUE, time=["D1"], compare={"op": "difference", "left": "fact", "right": "N1"})
    result = run(answer_pg, MFG, "What is the average order value in 2024?", Script([live]))
    assert result["status"] == "clarify" and "average" in result["reason"], result.get("reason")


def test_records_with_no_rows_are_refused_plainly(answer_pg):
    live = plan(measure="metric/sales_ordered_units", filters=[{"field": "field/Production_Product/FinishedGoodsFlag", "value": 1}])
    result = run(answer_pg, MFG, "How many products have never been ordered?", Script([live]))
    assert result["status"] == "refused" and "no matching rows" in result["reason"], result.get("reason")
