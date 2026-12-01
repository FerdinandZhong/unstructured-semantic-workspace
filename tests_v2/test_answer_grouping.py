"""Grouped, ranked and two-value answers (plan 2026-11-24-v2-ask-grouping, T1 to T4).

Each test states one mechanism with scripted model replies (every model is a FAKE); the SQL is real (the test
database). A grouped answer is checked against the single-value answer of the same question for one group, so no
figure is copied from the data into this file."""
import json

import pytest

import semantic_pipeline_v2.answer_path as ap
from semantic_pipeline_v2 import identifier_mask
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.metric_sql import (Filter, MetricPlan, _compile, _dataset_schema, _list_metric_defs,
                                             guard_limits_for, guard_sql)
from semantic_pipeline_v2.workspace import load_workspace
from test_answer_plan import ADMIN, FIN, MFG, CASA, Script, plan, run

REVENUE, ORDERS = "metric/sales_line_revenue", "metric/sales_order_count"
COUNT = "metric/casa_transaction_count"
PRODUCT = "field/Production_Product/Name"
TERRITORY = "field/Sales_SalesOrderHeader/TerritoryID"
CUSTOMER = "field/CASA_Txn/CustomerID"
CURRENCY = "field/CASA_Txn/Currency"
SUBTOTAL = "field/Sales_SalesOrderHeader/SubTotal"
ORDERED = "field/Sales_SalesOrderHeader/OrderDate"


def answered(result):
    assert result["status"] == "answered", (result["status"], result.get("reason"))
    return result


def rows(result):
    return answered(result)["groups"]["rows"]


# ---------------------------------------------------------------- T1 grouped and ranked answers

def test_g1_top_five_products_by_revenue(answer_pg):
    asked = "What were the top 5 products by revenue in 2024?"
    result = run(answer_pg, MFG, asked, Script([plan(measure=REVENUE, time=["D1"], group_by=PRODUCT, order="desc", limit=5)]))
    top = rows(result)
    assert len(top) == 5 and [r["value"] for r in top] == sorted((r["value"] for r in top), reverse=True)
    assert result["conclusion"].startswith(top[0]["label"])
    one = run(answer_pg, MFG, f"What was the revenue of {top[0]['label']} in 2024?",
              Script([plan(measure=REVENUE, time=["D1"], filters=[{"field": PRODUCT, "value": top[0]["label"]}])]))
    assert answered(one)["conclusion"] == pytest.approx(top[0]["value"], abs=0.01)
    assert "GROUP BY" in result["facts"][0]["sql"]


def test_g2_fewest_orders_per_territory(answer_pg):
    asked = "Which sales territory had the fewest orders in 2024?"
    result = run(answer_pg, MFG, asked, Script([plan(measure=ORDERS, time=["D1"], group_by=TERRITORY, order="asc", limit=1)]))
    [low] = rows(result)
    one = run(answer_pg, MFG, f"How many orders were placed in sales territory {low['label']} in 2024?",
              Script([plan(measure=ORDERS, time=["D1"], filters=[{"field": TERRITORY, "value": low["label"]}])]))
    assert answered(one)["conclusion"] == low["value"]
    assert result["groups"]["order"] == "asc"


def test_g3_casa_count_by_currency_adds_up_to_the_day(answer_pg):
    asked = "What was the CASA transaction count by currency on 6 November 2026?"
    result = run(answer_pg, FIN, asked, Script([plan(measure=COUNT, time=["D1"], group_by=CURRENCY)]))
    found = rows(result)
    assert {r["label"] for r in found} <= {"EUR", "HKD", "JPY", "SGD", "USD"} and len(found) > 1
    total = run(answer_pg, FIN, "What was the CASA transaction count on 6 November 2026?", Script([plan(measure=COUNT, time=["D1"])]))
    assert sum(r["value"] for r in found) == answered(total)["conclusion"]


def test_g4_revenue_month_by_month(answer_pg):
    asked = "What was the revenue month by month in 2024?"
    result = run(answer_pg, MFG, asked, Script([plan(measure=REVENUE, time=["D1"], group_by="month")]))
    found = rows(result)
    labels = [r["label"] for r in found]
    assert labels == sorted(labels) and all(label.startswith("2024-") for label in labels) and 1 < len(labels) <= 12
    year = run(answer_pg, MFG, "What was the revenue in 2024?", Script([plan(measure=REVENUE, time=["D1"])]))
    assert sum(r["value"] for r in found) == pytest.approx(answered(year)["conclusion"], abs=0.05)
    # round 2 (W5): a trend concludes with a sentence (groups, highest, total), never None
    assert result["groups"]["order"] is None and result["conclusion"].startswith("Groups by month: 12.")


def test_g5_which_customer_most_asks_date_and_currency_once_and_keeps_the_question(answer_pg):
    asked = "which customer has the most transaction amount?"
    ranked = plan(measure=CASA, group_by=CUSTOMER, order="desc", limit=1)
    result = run(answer_pg, FIN, asked, Script([ranked]))
    assert result["status"] == "clarify" and "currency" in result["reason"], result.get("reason")
    assert result["hints"] and all(h["text"].lower().startswith("which customer has the most transaction amount ")
                                   for h in result["hints"]), [h["text"] for h in result["hints"]]
    hint = result["hints"][0]
    currency = hint["label"].split(" · ")[1]
    again = run(answer_pg, FIN, hint["text"], Script([{**ranked, "time": ["D1"],
                                                      "filters": [{"field": CURRENCY, "value": currency}]}]))
    [top] = rows(again)
    assert again["conclusion"].startswith(top["label"])


def test_g6_a_grouped_amount_over_several_currencies_is_not_summed(answer_pg):
    asked = "Which customer had the largest CASA transaction amount on 6 November 2026?"
    result = run(answer_pg, FIN, asked, Script([plan(measure="field/CASA_Txn/Amount", aggregate="sum", time=["D1"],
                                                     group_by=CUSTOMER, order="desc", limit=1)]))
    assert result["status"] == "clarify" and "currenc" in result["reason"].lower(), result.get("reason")
    assert not result["facts"]


def test_g7_a_long_breakdown_is_cut_at_twenty_rows_and_says_so(answer_pg):
    result = run(answer_pg, MFG, "What was the revenue by product in 2024?",
                 Script([plan(measure=REVENUE, time=["D1"], group_by=PRODUCT)]))
    assert len(rows(result)) == ap.MAX_GROUP_ROWS and result["groups"]["cut"] is True


def restricted_finance():
    ws = load_workspace(FIN)
    sources = []
    for s in ws["sources"]:
        sources.append({**s, "access": "withheld"} if s.get("kind") == "workbook" else s)
    sources.append({"id": "fs:source:casa-only", "kind": "synthetic-extract", "title": "CASA extract", "access": "allowed",
                    "structuredImport": {"tables": [{"name": "CASA_Txn"}]}})
    return {**ws, "sources": sources}


def test_g8_a_grouping_on_a_withheld_table_is_refused_and_customer_labels_are_masked(answer_pg):
    ws = restricted_finance()
    reader = {"id": "r", "role": "restricted", "datasets": [FIN], "withheld": [s["id"] for s in ws["sources"] if s.get("kind") == "workbook"]}
    ask = lambda q, p: ap.answer(q, ws, reader, database=answer_pg, chunks=None, entity_keys=EntityKeys(ws), chat=Script([p]))  # noqa: E731
    asked = "What was the CASA transaction count by customer segment on 6 November 2026?"
    hidden = ask(asked, plan(measure=COUNT, time=["D1"], group_by="field/Customers/CustomerSegment"))
    assert hidden["status"] == "refused" and hidden["refusalReason"] == "source withheld", hidden.get("reason")
    assert "groups" not in hidden and not hidden["facts"]
    shown = ask("What was the CASA transaction count by channel on 6 November 2026?",
                plan(measure=COUNT, time=["D1"], group_by="field/CASA_Txn/Channel"))
    assert rows(shown)
    ranked = ask("Which customer made the most CASA transactions on 6 November 2026?",
                 plan(measure=COUNT, time=["D1"], group_by=CUSTOMER, order="desc", limit=3))
    labels = [r["label"] for r in rows(ranked)]
    held = {"customer": set(EntityKeys(ws).values("CASA_Txn", "CustomerID")), "account": set(), "manager": set()}
    masked = json.dumps(identifier_mask.mask(ranked, held))
    assert labels and not any(label in masked for label in labels)


def test_g9_the_guard_passes_the_grouped_shape_only(answer_pg):
    defs = _list_metric_defs(answer_pg, MFG)
    revenue = next(d for d in defs if d["id"].endswith(REVENUE))
    schema = _dataset_schema(MFG)
    p = MetricPlan(metric="sales_line_revenue", filters=[Filter(field="Sales_SalesOrderHeader.OrderDate", op=">=", value="2024-01-01")])
    for group in (("Production_Product", "Name", None), ("Sales_SalesOrderHeader", "OrderDate", "month")):
        sql, tables = _compile(revenue, p, MFG, defs, 3, group=group, order="desc", limit=6)
        columns, literals, funcs = guard_limits_for(revenue, p, defs, tables, group=group, limit=6)
        guard_sql(sql, tables, schema, columns=columns, literals=literals, funcs=funcs, grouped=True)
        with pytest.raises(ValueError):          # the same SQL is refused where no grouping was asked for
            guard_sql(sql, tables, schema, columns=columns, literals=literals, funcs=funcs)
    bad = [sql.replace("GROUP BY 1", "GROUP BY 1, 2"),
           sql.replace("AS group_key,", "AS group_key, sales_salesorderdetail.productid AS x,"),
           sql.replace("ORDER BY 2 DESC NULLS LAST", "ORDER BY sales_salesorderdetail.productid")]
    for text in bad:
        with pytest.raises(ValueError):
            guard_sql(text, tables, schema, columns=columns, literals=literals, funcs=funcs, grouped=True)


def test_g10_a_grouping_no_declared_path_reaches_never_drops_the_grouping_silently(answer_pg):
    result = run(answer_pg, MFG, "How many orders were placed per product colour in 2024?",
                 Script([plan(measure=ORDERS, time=["D1"], group_by="field/Production_Product/Color")]))
    assert result["status"] == "clarify", result.get("reason")
    assert all(h["label"] == ap.ONE_TOTAL for h in result.get("hints") or [])


def test_g11_values_of_the_grouping_field_written_as_filters_are_the_groups(answer_pg):
    every = [{"field": TERRITORY, "value": str(n)} for n in range(1, 11)]
    result = run(answer_pg, MFG, "How many orders were placed in each sales region in 2023?",
                 Script([plan(measure=ORDERS, time=["D1"], group_by=TERRITORY, filters=every)]))
    assert len(rows(result)) > 1


# ---------------------------------------------------------------- T2 no silent drops

def test_a1_an_average_is_not_answered_with_a_total(answer_pg):
    result = run(answer_pg, MFG, "What is the average order value in 2024?", Script([plan(measure=REVENUE, time=["D1"])]))
    assert result["status"] != "answered" and "average" in result["reason"], result.get("reason")
    assert all("average" in h["text"].lower() for h in result.get("hints") or [])


def test_a2_an_average_of_a_recorded_field_is_its_average(answer_pg):
    asked = "What was the average order subtotal in 2024?"
    result = answered(run(answer_pg, MFG, asked, Script([plan(measure=SUBTOTAL, aggregate="sum", time=["D1"], time_field=ORDERED)])))
    total = answered(run(answer_pg, MFG, "What was the total order subtotal in 2024?",
                         Script([plan(measure=SUBTOTAL, aggregate="sum", time=["D1"], time_field=ORDERED)])))
    count = answered(run(answer_pg, MFG, "How many order subtotals were recorded in 2024?",
                         Script([plan(measure=SUBTOTAL, aggregate="count", time=["D1"], time_field=ORDERED)])))
    assert result["conclusion"] == pytest.approx(total["conclusion"] / count["conclusion"], rel=1e-6)
    assert "AVG(" in result["facts"][0]["sql"].upper()
    direct = answered(run(answer_pg, MFG, asked, Script([plan(measure=SUBTOTAL, aggregate="avg", time=["D1"], time_field=ORDERED)])))
    assert direct["conclusion"] == result["conclusion"]


def test_a3_a_median_is_refused_as_unsupported(answer_pg):
    result = run(answer_pg, MFG, "What was the median order subtotal in 2024?",
                 Script([plan(measure=SUBTOTAL, aggregate="sum", time=["D1"], time_field=ORDERED)]))
    assert result["status"] == "refused" and "median" in result["reason"], result.get("reason")


def test_a4_a_second_measure_is_not_dropped(answer_pg):
    result = run(answer_pg, MFG, "What were the revenue and the number of orders in 2024?",
                 Script([plan(measure=REVENUE, time=["D1"])]))
    assert result["status"] != "answered", result.get("conclusion")
    texts = [h["text"] for h in result.get("hints") or []]
    assert any("revenue" in t.lower() and "2024" in t for t in texts) and any("order count" in t.lower() and "2024" in t for t in texts), texts


CONTRACT = {"contract-51131": "Supply contract for sales order 51131. The supplier promises a delivery date of 1 June 2011 "
                              "for every line of this order."}


def test_a5_any_contract_is_not_answered_from_one_order(answer_pg):
    asked = "Does any contract promise a delivery date earlier than the recorded due date of its order?"
    need = {"need": "the promised delivery date", "type": "date", "party": None, "required": True}
    chat = Script([plan(measure="field/Sales_SalesOrderHeader/DueDate", aggregate="value", evidence=[need], answer="boolean",
                        compare={"op": "<", "left": "V1", "right": "fact"})],
                  [{"found": [{"need": 1, "clause": 1, "value": "1 June 2011"}], "supporting": [], "summary": ""}])
    result = run(answer_pg, MFG, asked, chat, docs=CONTRACT)
    assert result["status"] != "answered", (result.get("conclusion"), result.get("reason"))
    assert "one" in result["reason"].lower(), result["reason"]


BALANCE = {"balances": "Relationship review. Jade Logistics holds the highest CASA balance of the portfolio, SGD 2.1 million."}


def test_a6_a_ranking_is_never_answered_from_one_document_value(answer_pg):
    need = {"need": "the customer with the highest CASA balance", "type": "text", "party": None, "required": True}
    chat = Script([plan(evidence=[need], answer="text")],
                  [{"found": [{"need": 1, "clause": 1, "value": "Jade Logistics"}], "supporting": [], "summary": ""}])
    result = run(answer_pg, FIN, "Which customer has the highest CASA balance?", chat, docs=BALANCE)
    assert result["status"] != "answered", result.get("conclusion")


def test_a7_a_ranking_with_no_grouping_is_not_answered_as_one_total(answer_pg):
    # Changed in round 3 (24 November 2026): one field the question names ("sales territory") is the grouping, so the
    # ranking is answered (was: a clarification with that one field as its only choice). Never one total.
    asked = "Which sales territory had the fewest orders in 2024?"
    result = run(answer_pg, MFG, asked, Script([plan(measure=ORDERS, time=["D1"])]))
    assert result["status"] == "answered" and result["groups"]["order"] == "asc" and len(result["groups"]["rows"]) == 1


def test_a7_a_ranking_whose_words_name_several_fields_asks_which(answer_pg):
    asked = "Which branch had the most CASA transactions on 6 November 2026?"
    result = run(answer_pg, FIN, asked, Script([plan(measure="metric/casa_transaction_count", time=["D1"])]))
    assert result["status"] == "clarify" and len(result["hints"]) > 1, (result["status"], result.get("hints"))
    assert all(h["text"].startswith("Which branch had the most CASA transactions") for h in result["hints"])


# ---------------------------------------------------------------- T3 two values of one measure

def single(pg, year):
    return answered(run(pg, MFG, f"What was the revenue in {year}?", Script([plan(measure=REVENUE, time=["D1"])])))["conclusion"]


@pytest.mark.parametrize("combine", ["compare", None])
def test_c1_growth_from_one_year_to_the_next(answer_pg, combine):
    result = answered(run(answer_pg, MFG, "Did revenue grow from 2023 to 2024?",
                          Script([plan(measure=REVENUE, time=["D1", "D2"], answer="boolean", combine=combine)])))
    a, b = single(answer_pg, 2023), single(answer_pg, 2024)
    assert [f["value"] for f in result["facts"]] == [pytest.approx(a), pytest.approx(b)]
    c = result["comparison"]
    assert c["difference"] == pytest.approx(b - a, abs=0.01) and c["percent"] == pytest.approx((b - a) / a * 100, abs=0.01)
    assert result["comparison"]["value"] is (b > a) and result["conclusion"].startswith("Yes" if b > a else "No")   # round 5: the conclusion says by how much


def test_c2_two_territories_in_one_year(answer_pg):
    asked = "Compare the orders of sales territory 4 and 9 in 2023"
    result = answered(run(answer_pg, MFG, asked, Script([plan(measure=ORDERS, time=["D1"], combine="compare",
                                                              filters=[{"field": TERRITORY, "value": "4"},
                                                                       {"field": TERRITORY, "value": "9"}])])))
    four, nine = (answered(run(answer_pg, MFG, f"How many orders in territory {n} in 2023?",
                               Script([plan(measure=ORDERS, time=["D1"], filters=[{"field": TERRITORY, "value": str(n)}])])))["conclusion"]
                  for n in (4, 9))
    assert [f["value"] for f in result["facts"]] == [four, nine]
    assert result["comparison"]["difference"] == nine - four


def test_c3_share_of_a_total(answer_pg):
    asked = "What share of 2024 revenue came from sales territory 4?"
    result = answered(run(answer_pg, MFG, asked, Script([plan(measure=REVENUE, time=["D1"], combine="share",
                                                              filters=[{"field": TERRITORY, "value": "4"}])])))
    part, whole = (f["value"] for f in result["facts"])
    assert whole == pytest.approx(single(answer_pg, 2024))
    assert result["conclusion"] == pytest.approx(round(part / whole * 100, 2))
    without = answered(run(answer_pg, MFG, asked, Script([plan(measure=REVENUE, time=["D1"],
                                                               filters=[{"field": TERRITORY, "value": "4"}])])))
    assert without["conclusion"] == result["conclusion"]      # the question's own word makes it a share


def test_c4_a_share_with_no_part_is_a_clarification(answer_pg):
    result = run(answer_pg, MFG, "What share of revenue was made in 2024?", Script([plan(measure=REVENUE, time=["D1"], combine="share")]))
    assert result["status"] == "clarify", result.get("conclusion")


# ---------------------------------------------------------------- T4 clarification choices keep the intent

def test_h1_a_choice_after_a_planning_failure_is_never_an_identifier(answer_pg):
    bad = plan(measure="field/Customers/CustomerID", filters=[{"field": "field/Customers/Nope", "value": "x"}])
    result = run(answer_pg, FIN, "Which customer has the most transaction amount?", Script([bad, bad]))
    assert result["refusalReason"] == "not planned"
    assert not any("Customer ID" in h["text"] or "Customer ID" in h["label"] for h in result.get("hints") or []), result.get("hints")


def test_h2_a_value_of_a_numeric_column_lists_no_raw_numbers(answer_pg):
    asked = "What was the CASA transaction value of 10401.2 on 6 November 2026?"
    result = run(answer_pg, FIN, asked, Script([plan(measure=CASA, time=["D1"],
                                                     filters=[{"field": "field/CASA_Txn/Amount", "value": "10401.25"}])]))
    assert result["status"] == "clarify"
    assert "Known values include" not in result["reason"] and "figure" in result["reason"], result["reason"]
    assert not result.get("hints")


# ---------------------------------------------------------------- the question's words settle what the plan leaves out
# The plan prompt is pinned by recorded replies, so a live plan carries group_by but never order, limit, combine or a
# bucket: code reads them from the question, as `_wording` does.

def test_g12_top_n_and_which_set_the_order_and_size_of_a_ranking(answer_pg):
    top = run(answer_pg, MFG, "What were the top 5 products by revenue in 2024?",
              Script([plan(measure=REVENUE, time=["D1"], group_by=PRODUCT)]))
    assert len(rows(top)) == 5 and top["groups"]["order"] == "desc" and top["groups"]["cut"] is False
    low = run(answer_pg, MFG, "Which sales territory had the fewest orders in 2024?",
              Script([plan(measure=ORDERS, time=["D1"], group_by=TERRITORY)]))
    assert len(rows(low)) == 1 and low["groups"]["order"] == "asc"


@pytest.mark.parametrize("group_by", [None, ORDERED])
def test_g13_month_by_month_is_a_month_bucket(answer_pg, group_by):
    result = run(answer_pg, MFG, "What was the revenue month by month in 2024?",
                 Script([plan(measure=REVENUE, time=["D1"], group_by=group_by)]))
    assert [r["label"][:5] for r in rows(result)] == ["2024-"] * len(result["groups"]["rows"]) and result["groups"]["by"] == "month"
