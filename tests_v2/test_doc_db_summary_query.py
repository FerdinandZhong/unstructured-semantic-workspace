"""DS-7 to DS-11, DS-17, DS-18 (B2): scope, periods, queries, comparison, missing values, coverage. Offline tests use a
scripted runner (the part that reads the database); DS-18 runs the real guarded compiler on the private PostgreSQL
the answer-path tests start (synthetic manufacturing demo data; skipped without V2_PG_BIN)."""
from decimal import Decimal

import pytest

from semantic_pipeline_v2 import doc_db_summary as ds
from test_doc_db_summary import BENCH, PLAN, QTY, link, term

CUST = "Sales_Customer.CustomerID=29683"
PROD = "Production_Product.ProductID=782"
RANGE = {"from": "2024-01-01", "to": "2024-12-31"}


def row(**kw):
    base = {"definition": QTY, "entity_keys": sorted([CUST, PROD]), "period": RANGE, "stated": "8", "unit": "units",
            "bound": "at_least", "aggregate": "sum", "status": "ok", "bound_unsure": False, "reviewed": False,
            "amended_from": [], "scope": "stated", "condition": "", "citations": [{"kind": "term", "id": 1, "source_id": "MFG-ZH-04", "chunk_id": "c1"}]}
    return {**base, **kw}


class Runner:
    """Scripted database: {(measure, aggregate): value or None}; records every call."""

    def __init__(self, values, unit="units", currency=None, currency_column=None, needs_period=True, mismatch=None, currencies=None):
        self.values, self.calls, self.unit, self.currency, self.column, self.period_needed = values, [], unit, currency, currency_column, needs_period
        self.mismatch, self.currencies_held = mismatch, currencies

    def needs_period(self, measure, aggregate, keys):
        return self.period_needed

    def __call__(self, measure, aggregate, keys, period, currency=None):
        self.calls.append((measure, aggregate, tuple(keys), period))
        self.currencies = [*getattr(self, "currencies", []), currency]
        v = self.values.get((measure, aggregate))
        return None if v is None else {"value": v, "sql": f"SELECT {aggregate}({measure})", "unit": self.unit,
                                       "currency": self.currency, "currency_column": self.column,
                                       "mismatch": self.mismatch, "currencies": self.currencies_held}


def run(rows, runner, plan=None, **kw):
    return ds.evaluate(rows, plan if plan is not None else PLAN, runner, **kw)


class Keys:
    """The slice of EvidenceLinks.EntityKeys the scope rule reads."""
    single_key = {"Sales_Store": "BusinessEntityID", "Production_Product": "ProductID"}
    model = {"datasets": []}
    fields = {"Sales_Store": ["BusinessEntityID", "Name"], "Production_Product": ["ProductID", "Name"]}
    children = {}
    data = {"Sales_Store": [{"BusinessEntityID": "555", "Name": "First Department Stores"}],
            "Production_Product": [{"ProductID": "782", "Name": "Mountain-200 Black, 38"}]}

    def rows(self, table):
        return self.data[table]

    def row(self, table, column, value):
        return next((r for r in self.data.get(table, []) if r.get(column) == value), None)


# ---------------------------------------------------------------- DS-7: records

def test_only_ok_rows_are_queried_and_the_others_keep_their_status():
    rows = [row(), row(status="conflict"), row(status="ambiguous"), row(status="not matched")]
    runner = Runner({(QTY, "sum"): 5})
    out = run(rows, runner)["rows"]
    assert len(runner.calls) == 1
    assert [r["result"] for r in out] == ["not met", None, None, None] and [r["status"] for r in out][1:] == ["conflict", "ambiguous", "not matched"]


def test_a_row_with_only_inherited_keys_is_labelled_and_still_computed():
    runner = Runner({(QTY, "sum"): 5})
    out = run([row(scope="inherited")], runner)["rows"][0]
    assert out["scope"] == "inherited" and out["recorded"] == "5" and len(runner.calls) == 1


def test_a_passage_naming_a_record_the_keys_lack_is_scope_unsure_and_not_computed():
    runner = Runner({(QTY, "sum"): 5})
    texts = {"c1": "First Department Stores: 2024年度最低采购量: 8", "c2": "2024年度最低采购量: 8"}
    cite = lambda n, c: [{"kind": "term", "id": n, "source_id": "MFG-ZH-04", "chunk_id": c}]   # noqa: E731
    out = run([row(entity_keys=[PROD], citations=cite(1, "c1")),
               row(entity_keys=[PROD, "Sales_Store.BusinessEntityID=555"], citations=cite(2, "c1")),
               row(entity_keys=[PROD], citations=cite(3, "c2"))],
              runner, passages=texts.get, names=ds.name_index(Keys(), min_rows=0))["rows"]
    assert [r["scope"] for r in out] == ["scope_unsure", "stated", "stated"]
    assert out[0]["result"] is None and out[0]["reason"] and len(runner.calls) == 2


def test_a_bad_key_or_a_bad_value_makes_that_row_not_computed_and_never_crashes():
    runner = Runner({(QTY, "sum"): 5})
    out = run([row(entity_keys=["nonsense"]), row(stated="N/A"), row()], runner, passages={"c1": "x"}.get,
              names={"zzz": {"Sales_Store.BusinessEntityID=1"}}, entity_keys=Keys(),
              exists=lambda keys: True)["rows"]
    assert out[0]["result"] == "not computed" and out[1]["result"] == "not comparable" and out[2]["result"] == "not met"


@pytest.fixture(scope="module")
def ek():
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from semantic_pipeline_v2.workspace import load_workspace
    return EntityKeys(load_workspace("manufacturing"))


def _scopes(ek, rows, texts):
    names = ds.name_index(ek)
    out = ds.evaluate(rows, PLAN, Runner({}), passages=texts.get, names=names, entity_keys=ek)["rows"]
    return [r["scope"] for r in out]


def test_the_real_entity_keys_give_no_false_scope_unsure_and_siblings_in_a_list_are_not_unknown_scope(ek):
    cite = lambda c: [{"kind": "term", "id": 1, "source_id": "D", "chunk_id": c}]   # noqa: E731
    texts = {"b1": "第二条 2024年度最低采购量: 8。客户 First Department Stores 采购产品 Mountain-200 Black, 38，销售订单 SO61202。",
             "b2": "第四条 供应商 Vista Road Bikes 的不合格率不得超过 2.00%（以每个日历年收货数量计）。",
             "b4": "Efficient Cycling 与卖方确认：Touring-1000 Blue, 46 的数量由 2 变更为 3，交货日期为 2024年10月25日。",
             "two": "Mountain-200 Black, 38 的最低采购量为 8；Road-650 Red, 44 的最低采购量为 10。",
             "other": "Road-650 Red, 44 的最低采购量为 10。"}
    rows = [row(entity_keys=sorted([CUST, PROD]), citations=cite("b1")),
            row(definition=NUM, entity_keys=["Purchasing_Vendor.BusinessEntityID=1538"], citations=cite("b2")),
            row(entity_keys=sorted(["Sales_Customer.CustomerID=29863", "Production_Product.ProductID=966"]), citations=cite("b4")),
            row(entity_keys=sorted([CUST, PROD]), citations=cite("two")),       # the row's own product is named: the other is a sibling
            row(entity_keys=sorted([CUST, PROD]), citations=cite("other"))]     # the row's own product is not named
    assert _scopes(ek, rows, texts) == ["stated", "stated", "stated", "stated", "scope_unsure"]


# ---------------------------------------------------------------- DS-8: periods

def test_the_plans_period_narrows_the_rows_and_no_period_is_not_queried():
    runner = Runner({(QTY, "sum"): 5})
    out = run([row(period=""), row(period="", stated="10"), row()], runner, plan={**PLAN, "period": "2024"})["rows"]
    assert [r["queried_period"] for r in out] == [RANGE] * 3          # the plan's year fills a row with none
    out = run([row(period="")], runner, plan={**PLAN, "period": None})["rows"][0]
    assert out["result"] is None and out["status"] == "no period" and "no period" in out["assumption"].lower() and len(runner.calls) == 3
    q3 = run([row(period=RANGE)], runner, plan={**PLAN, "period": "June 2024"})["rows"][0]
    assert q3["queried_period"] == {"from": "2024-06-01", "to": "2024-06-30"}
    outside = run([row(period={"from": "2023-01-01", "to": "2023-12-31"})], runner, plan={**PLAN, "period": "2024"})["rows"][0]
    assert outside["status"] == "outside period" and "outside" in outside["reason"] and outside["result"] is None


def test_year_month_periods_parse_and_an_unreadable_question_period_is_said_never_dropped_silently():
    runner = Runner({(QTY, "sum"): 5})
    r = run([row(period="2024-10")], runner, plan={**PLAN, "period": None})["rows"][0]
    assert r["queried_period"] == {"from": "2024-10-01", "to": "2024-10-31"}
    r = run([row()], runner, plan={**PLAN, "period": "2024-10"})["rows"][0]
    assert r["queried_period"] == {"from": "2024-10-01", "to": "2024-10-31"}
    two = run([row(period="")], runner, plan={**PLAN, "period": "2023 and 2024"})["rows"][0]
    assert two["status"] == "no period" and "2023 and 2024" in two["assumption"]
    bad = run([row()], runner, plan={**PLAN, "period": "around then"})["rows"][0]
    assert bad["queried_period"] == RANGE and "around then" in bad["assumption"]


def test_a_row_runs_without_a_period_when_the_runner_says_none_is_needed():
    runner = Runner({(QTY, "sum"): 5}, needs_period=False)
    out = run([row(period="")], runner, plan={**PLAN, "period": None})["rows"][0]
    assert out["result"] == "not met" and runner.calls[0][3] is None and out["queried_period"] is None


# ---------------------------------------------------------------- DS-9: queries

UNIT_PRICE = "Sales_SalesOrderDetail.UnitPrice"
DAYS = "Production_Product.DaysToManufacture"


def test_each_row_queries_its_own_definition_and_the_plan_may_map_a_definition_to_another_measure():
    runner = Runner({(QTY, "sum"): 5, (DAYS, "none"): 4})
    plan = {**PLAN, "document_definitions": [QTY, DAYS]}
    out = run([row(), row(definition=DAYS, aggregate="none", bound="at_most", stated="3", unit="days")], runner, plan=plan)["rows"]
    assert [c[:2] for c in runner.calls] == [(QTY, "sum"), (DAYS, "none")]
    assert out[0]["detail"]["sql"] == [f"SELECT sum({QTY})"] and out[1]["recorded"] == "4"
    runner = Runner({(UNIT_PRICE, "sum"): 9})
    run([row()], runner, plan={**PLAN, "measures": {QTY: UNIT_PRICE}})
    assert runner.calls[0][:2] == (UNIT_PRICE, "sum")


def test_a_ratio_plan_does_not_touch_a_row_that_is_not_a_ratio():
    plan = {**PLAN, "document_definitions": [QTY, NUM], "measures": {QTY: {"numerator": NUM, "denominator": DEN}, NUM: {"numerator": NUM, "denominator": DEN}}}
    runner = Runner({(QTY, "sum"): 5, (NUM, "sum"): 1, (DEN, "sum"): 50})
    out = run([row(), row(definition=NUM, aggregate="ratio", bound="at_most", stated="3", unit="%")], runner, plan=plan)["rows"]
    assert [c[:2] for c in runner.calls] == [(QTY, "sum"), (NUM, "sum"), (DEN, "sum")] and out[0]["recorded"] == "5"
    ratio_without_parts = run([row(definition=NUM, aggregate="ratio", stated="2")], Runner({}))["rows"][0]
    assert ratio_without_parts["result"] == "not computed" and "ratio" in ratio_without_parts["reason"]


def test_more_than_50_queries_return_a_clarification_and_a_ratio_row_counts_two():
    runner = Runner({(QTY, "sum"): 5})
    mk = lambda n: row(entity_keys=[f"Production_Product.ProductID={n}"], citations=[{"kind": "term", "id": n, "source_id": f"D{n % 3}", "chunk_id": "c"}])   # noqa: E731
    rows = [mk(n) for n in range(51)]
    out = run(rows, runner)
    assert runner.calls == [] and "51" in out["clarification"] and "D0" in out["clarification"] and "2024" in out["clarification"]
    assert not run(rows[:50], runner)["clarification"] and len(runner.calls) == 50
    plan = {**PLAN, "document_definitions": [NUM], "measures": {NUM: {"numerator": NUM, "denominator": DEN}}}
    ratio = lambda n: row(definition=NUM, aggregate="ratio", entity_keys=[f"V.K={n}"])   # noqa: E731
    runner = Runner({(NUM, "sum"): 1, (DEN, "sum"): 10})
    assert run([ratio(n) for n in range(26)], runner, plan=plan)["clarification"] and runner.calls == []
    assert not run([ratio(n) for n in range(25)], runner, plan=plan)["clarification"] and len(runner.calls) == 50


# ---------------------------------------------------------------- DS-10: comparison, exact, with directions

def one(value, runner_unit="units", **kw):
    r = row(**kw)
    return run([r], Runner({(r["definition"], r["aggregate"]): value}, unit=runner_unit))["rows"][0]


def test_bounds_give_meets_within_and_agrees_with_decimal_gaps_and_directions():
    low = one(5)
    assert (low["test"], low["result"], low["gap"], low["gap_unit"], low["gap_direction"]) == ("meets", "not met", "3", "units", "under")
    assert one(10, stated="10")["result"] == "met" and one(10, stated="10")["gap"] == "0"
    over = one(6, bound="at_most", stated="5")
    assert (over["test"], over["result"], over["gap"], over["gap_direction"]) == ("within", "not met", "1", "over")
    assert one(5, bound="at_most", stated="5")["result"] == "met"
    same, diff = one(5, bound="equals", stated="5"), one(6, bound="equals", stated="5")
    assert (same["test"], same["result"], diff["result"], diff["gap"], diff["gap_direction"]) == ("equals", "agrees", "differs", "1", "over")
    assert one(5.001, bound="equals", stated="5")["result"] == "differs"            # no tolerance
    assert one(Decimal("0.10"), stated="0.30")["gap"] == "0.20"


def test_precision_exact_values_show_their_own_digits_and_a_ratio_rounds_to_the_stated_precision():
    r = one(Decimal("2.004"), bound="at_most", stated="2.00", unit="%", runner_unit="%")
    assert (r["recorded"], r["result"], r["gap"], r["gap_direction"]) == ("2.004", "not met", "0.004", "over")
    b5 = one(Decimal("1376.994"), definition=UNIT_PRICE, aggregate="none", bound="equals", stated="2294.99", unit="", runner_unit="")
    assert (b5["recorded"], b5["result"], b5["gap"], b5["gap_direction"]) == ("1376.994", "differs", "917.996", "under")
    plan = {**PLAN, "document_definitions": [NUM], "measures": {NUM: {"numerator": NUM, "denominator": DEN}}}
    # 2.004% as a ratio shows 2.004 at 4 decimals, because 2.00 would hide the verdict
    r = run([row(definition=NUM, aggregate="ratio", bound="at_most", stated="2.00", unit="%")], Runner({(NUM, "sum"): 2004, (DEN, "sum"): 100000}), plan=plan)["rows"][0]
    assert (r["recorded"], r["result"], r["gap"]) == ("2.0040", "not met", "0.0040")


def test_unsure_or_missing_bounds_are_not_compared_never_equals():
    for kw in ({"bound": None}, {"bound": "at_least", "bound_unsure": True}):
        out = one(5, **kw)
        assert out["result"] == "not compared" and out["recorded"] == "5" and out["test"] is None


def test_different_units_are_not_comparable_with_the_reason_and_percent_has_one_reading():
    out = run([row(unit="%")], Runner({(QTY, "sum"): 5}, unit="units (unit of measure not recorded)"))["rows"][0]
    assert out["result"] == "not comparable" and "%" in out["reason"] and out["gap"] is None
    word = one(Decimal("2.5"), bound="at_most", stated="2", unit="percent", runner_unit="ratio")
    assert word["result"] == "not met" and word["gap_unit"] == "percentage points"


def test_dates_and_text_are_compared_by_value_with_a_direction_in_days():
    due = dict(definition="Sales_SalesOrderHeader.DueDate", aggregate="none", bound="equals", stated="2024-10-25", unit="", runner_unit="")
    d = one("2024-10-11", **due)
    assert (d["result"], d["gap"], d["gap_unit"], d["gap_direction"]) == ("differs", "14", "days", "earlier")
    assert one("2024-11-01", **due)["gap_direction"] == "later" and one("2024-10-25", **due)["result"] == "agrees"
    late = one("2024-10-30", **{**due, "bound": "at_most"})
    assert (late["result"], late["gap"], late["gap_direction"]) == ("not met", "5", "later")
    text = dict(definition="Accounts.Status", aggregate="none", bound="equals", unit="", runner_unit="")
    assert one("Active", stated="Active", **text)["result"] == "agrees" and one("Closed", stated="Active", **text)["result"] == "differs"
    assert one("Closed", stated="Active", **{**text, "bound": "at_least"})["result"] == "not comparable"


def test_chinese_magnitude_words_are_read():
    assert ds._dec("3万") == 30000 and ds._dec("1.5千") == 1500 and ds._dec("1,200") == 1200
    out = one(25000, stated="3万")
    assert (out["result"], out["gap"]) == ("not met", "5000")


# ---------------------------------------------------------------- DS-11: zero, no record, coverage

def test_zero_over_an_existing_record_is_a_value_and_no_record_is_only_a_failed_lookup():
    exists = lambda keys: True   # noqa: E731
    within = run([row(bound="at_most", stated="5", aggregate="count")], Runner({(QTY, "count"): 0}), exists=exists)["rows"][0]
    assert (within["recorded"], within["result"]) == ("0", "met")
    short = run([row(stated="8")], Runner({}), exists=exists)["rows"][0]            # a sum over no rows: NULL, read as 0
    assert (short["recorded"], short["result"], short["gap"], short["gap_direction"]) == ("0", "not met", "8", "under")
    gone = Runner({(QTY, "sum"): 5})
    lost = run([row()], gone, exists=lambda keys: False)["rows"][0]
    assert lost["status"] == "not matched" and lost["result"] is None and gone.calls == []
    assert run([row(definition=DAYS, aggregate="none")], Runner({}), exists=exists)["rows"][0]["result"] == "no record"
    plan = {**PLAN, "document_definitions": [QTY, "Sales_SalesOrderDetail.UnitPrice"]}
    assert run([row()], Runner({(QTY, "sum"): 5}), plan=plan)["unstated"] == ["Sales_SalesOrderDetail.UnitPrice"]
    assert run([row()], Runner({(QTY, "sum"): 5}))["unstated"] == []


def test_the_default_existence_check_reads_the_entity_keys():
    keys = Keys()
    lost = run([row(entity_keys=["Production_Product.ProductID=999"])], Runner({}), entity_keys=keys)["rows"][0]
    assert lost["status"] == "not matched"
    found = run([row(entity_keys=["Production_Product.ProductID=782"])], Runner({(QTY, "sum"): 5}), entity_keys=keys)["rows"][0]
    assert found["status"] == "ok" and found["result"] == "not met"


def test_coverage_lists_unlinked_documents_whose_passages_hold_the_label_and_takes_no_value():
    docs = [{"source_id": "MFG-ZH-04", "title": "Framework agreement", "passages": ["minimum order quantity 8"]},
            {"source_id": "MFG-ZH-09", "title": "Other agreement", "passages": ["The Minimum  Order Quantity is 12 units."]},
            {"source_id": "MFG-ZH-10", "title": "Memo", "passages": ["nothing relevant"]}]
    out = ds.coverage(PLAN, [row()], docs, {QTY: ["Sales ordered quantity", "minimum order quantity"]})
    assert [(c["source_id"], c["definition"], c["note"]) for c in out] == [("MFG-ZH-09", QTY, "may state a value, not linked")]
    assert "value" not in out[0]


# ---------------------------------------------------------------- conditions and currencies

def test_a_row_with_a_condition_is_not_computed_never_over_the_wrong_rows():
    runner = Runner({(QTY, "sum"): 5})
    out = run([row(condition="credits")], runner)["rows"][0]
    assert out["result"] == "not computed" and out["reason"] == "condition not applied: credits" and runner.calls == []
    fact = ds.document_facts([], [term(1, "5", condition="credits")], {**PLAN, "document_definitions": [QTY]})[0][0]
    assert fact["condition"] == "credits"


def test_a_stated_currency_is_compared_only_with_the_same_currency():
    usd = dict(stated="45000", unit="USD", runner_unit="currency amount")
    column = run([row(**{k: v for k, v in usd.items() if k != "runner_unit"})], Runner({(QTY, "sum"): 43094}, currency_column="CurrencyCode"))["rows"][0]
    assert column["result"] == "not computed" and "currency not filtered" in column["reason"]
    other = run([row(unit="美元", stated="45000")], Runner({(QTY, "sum"): 43094}, currency="SGD"))["rows"][0]
    assert other["result"] == "not comparable" and "SGD" in other["reason"]
    same = run([row(unit="港币", stated="45000")], Runner({(QTY, "sum"): 43094}, currency="HKD"))["rows"][0]
    assert same["result"] == "not met" and same["gap"] == "1906"
    bare = run([row(unit="$", stated="45000")], Runner({(QTY, "sum"): 43094}, currency="USD"))["rows"][0]
    assert bare["result"] == "not comparable" and "unknown" in bare["reason"]
    unrecorded = run([row(unit="USD", stated="45000")], Runner({(QTY, "sum"): 43094}, unit="currency amount (currency not recorded)"))["rows"][0]
    assert unrecorded["result"] == "not met" and "not recorded" in unrecorded["note"]


# ---------------------------------------------------------------- DS-17: ratio

NUM, DEN = "Purchasing_PurchaseOrderDetail.RejectedQty", "Purchasing_PurchaseOrderDetail.ReceivedQty"
RATIO = {"numerator": NUM, "denominator": DEN}


def test_a_ratio_is_two_sums_divided_by_code():
    b2 = next(q for q in BENCH["questions"] if q["id"] == "DS-B2")["rows"][0]
    plan = {**PLAN, "document_definitions": [NUM], "measures": {NUM: RATIO}}
    runner = Runner({(NUM, "sum"): 411, (DEN, "sum"): 18700})
    out = run([row(definition=NUM, aggregate="ratio", bound="at_most", stated=b2["stated"], unit="%", entity_keys=["Purchasing_Vendor.BusinessEntityID=1538"])],
              runner, plan=plan)["rows"][0]
    assert [c[:2] for c in runner.calls] == [(NUM, "sum"), (DEN, "sum")]
    assert (out["recorded"], out["test"], out["result"], out["gap"], out["gap_unit"]) == (b2["recorded"], "within", "not met", b2["gap"], "percentage points")
    assert len(out["detail"]["sql"]) == 2 and out["detail"]["parts"] == {"numerator": "411", "denominator": "18700"}
    assert run([row(definition=NUM, aggregate="ratio", stated="2")], Runner({(NUM, "sum"): 1}), plan=plan)["rows"][0]["result"] == "no record"   # no received units


# ---------------------------------------------------------------- DS-18: the real compiler on local synthetic data

@pytest.fixture(scope="module")
def real(answer_pg):
    from semantic_pipeline_v2.access import project_workspace
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from semantic_pipeline_v2.workspace import load_workspace
    ws = project_workspace({"datasets": [load_workspace("manufacturing")], "reviewAvailable": False},
                           {"datasets": ["manufacturing"], "withheld": [], "role": "restricted"})["datasets"][0]
    return ds.sql_runner(ws, answer_pg, EntityKeys(ws))


def test_ds18_b1_minimum_takes_through_the_real_compiler(real):
    rows = [row(entity_keys=sorted([CUST, f"Production_Product.ProductID={p}"]), stated=s, citations=[{"kind": "term", "id": p, "chunk_id": "c", "source_id": "MFG-ZH-04"}])
            for p, s in (("782", "8"), ("867", "10"))]
    out = ds.evaluate(rows, PLAN, real)["rows"]
    expect = next(q for q in BENCH["questions"] if q["id"] == "DS-B1")["rows"]
    assert [(r["recorded"], r["result"], r["gap"]) for r in out] == [(e["recorded"], e["result"], e["gap"]) for e in expect]
    assert "salesorderheader.orderdate >= '2024-01-01'" in out[0]["detail"]["sql"][0] and "customerid = '29683'" in out[0]["detail"]["sql"][0]


def test_ds18_b2_rejection_ratio_through_the_real_compiler(real):
    plan = {**PLAN, "document_definitions": [NUM], "measures": {NUM: RATIO}}
    b2 = next(q for q in BENCH["questions"] if q["id"] == "DS-B2")["rows"][0]
    out = ds.evaluate([row(definition=NUM, aggregate="ratio", bound="at_most", stated="2.00", unit="%",
                           entity_keys=["Purchasing_Vendor.BusinessEntityID=1538"])], plan, real)["rows"][0]
    assert (out["detail"]["parts"], out["recorded"], out["gap"]) == ({"numerator": "411", "denominator": "18700"}, b2["recorded"], b2["gap"])


def test_ds18_a_pinned_record_needs_no_period_and_a_date_is_never_period_filtered(real):
    plan = {**PLAN, "document_definitions": [DAYS], "period": None}
    days = ds.evaluate([row(definition=DAYS, aggregate="none", bound="at_most", stated="3", unit="days", period="",
                            entity_keys=["Production_Product.ProductID=762"])], plan, real)["rows"][0]
    assert (days["recorded"], days["result"], days["gap"], days["gap_direction"]) == ("4", "not met", "1", "over")
    due = "Sales_SalesOrderHeader.DueDate"
    out = ds.evaluate([row(definition=due, aggregate="none", bound="equals", stated="2024-10-25", unit="", period=RANGE,
                           entity_keys=["Sales_SalesOrderHeader.SalesOrderID=57159"])], {**PLAN, "document_definitions": [due]}, real)["rows"][0]
    assert (out["recorded"], out["result"], out["gap"], out["gap_direction"]) == ("2024-10-11", "differs", "14", "earlier")
    assert "orderdate" not in out["detail"]["sql"][0]


def test_ds18_the_period_field_comes_from_the_tables_own_metric_and_an_unclear_one_is_not_computed(real):
    assert real.needs_period("Sales_Customer.CustomerID", "count", []) is False          # only a modification stamp: no time field
    assert real.needs_period(QTY, "sum", []) is True
    price = "Production_Product.ListPrice"                 # SellStartDate, SellEndDate, DiscontinuedDate: no one time field
    out = ds.evaluate([row(definition=price, aggregate="sum", stated="1", entity_keys=["Production_Product.ProductID=762"])],
                      {**PLAN, "document_definitions": [price]}, real)["rows"][0]
    assert out["result"] == "not computed" and "period field unclear" in out["reason"]


PASSAGE_2 = ("## 第二条 产品、协议单价及年度最低采购量\n甲方（买方）：First Department Stores\n序号 | 产品名称 | 规格型号 | 计量单位 | 协议单价（美元，不含税） | 2024年度最低采购量\n"
             "1 | Mountain-200 Black, 38 | BK-M68B-38 | 件 | 2294.99 | 8\n2 | Women's Mountain Shorts, S | SH-W890-S | 件 | 69.99 | 10")


def test_ds18_both_minimum_takes_of_the_real_second_clause_are_computed(real, ek):
    rows = [row(entity_keys=sorted([CUST, f"Production_Product.ProductID={p}"]), stated=s,
                citations=[{"kind": "term", "id": p, "chunk_id": "c2", "source_id": "MFG-ZH-04"}]) for p, s in (("782", "8"), ("867", "10"))]
    out = ds.evaluate(rows, PLAN, real, passages={"c2": PASSAGE_2}.get, entity_keys=ek)["rows"]
    assert [(r["scope"], r["recorded"], r["result"], r["gap"]) for r in out] == [("stated", "5", "not met", "3"), ("stated", "10", "met", "0")]


def test_ds18_keys_that_select_one_row_need_no_period(real):
    key = ["Sales_SalesOrderDetail.SalesOrderDetailID=62911"]
    plan = {**PLAN, "document_definitions": [QTY, "Sales_SalesOrderDetail.LineTotal"], "period": None}
    out = ds.evaluate([row(aggregate="none", bound="equals", stated="3", unit="", period="", entity_keys=key),
                       row(definition="Sales_SalesOrderDetail.LineTotal", aggregate="none", bound="equals", stated="4291.326", unit="", period="", entity_keys=key)],
                      plan, real)["rows"]
    assert [(r["recorded"], r["result"], r["gap"], r["gap_direction"]) for r in out] == [("2", "differs", "1", "under"), ("2860.884", "differs", "1430.442", "under")]


def test_ds18_a_currency_rate_id_is_not_a_currency_column(real):
    sub = "Sales_SalesOrderHeader.SubTotal"
    out = ds.evaluate([row(definition=sub, aggregate="none", bound="equals", stated="7303.056", unit="美元", period="",
                           entity_keys=["Sales_SalesOrderHeader.SalesOrderID=57159"])], {**PLAN, "document_definitions": [sub], "period": None}, real)["rows"][0]
    assert (out["recorded"], out["result"], out["gap"]) == ("5872.614", "differs", "1430.442")


@pytest.fixture(scope="module")
def finance(answer_pg):
    from semantic_pipeline_v2.access import project_workspace
    from semantic_pipeline_v2.evidence_links import EntityKeys
    from semantic_pipeline_v2.workspace import load_workspace
    ws = project_workspace({"datasets": [load_workspace("financial-services")], "reviewAvailable": False},
                           {"datasets": ["financial-services"], "withheld": [], "role": "restricted"})["datasets"][0]
    return ds.sql_runner(ws, answer_pg, EntityKeys(ws))


def test_ds18_a_stated_currency_filters_the_table_that_holds_several_currencies(finance):
    import csv
    from pathlib import Path
    sheet = Path(__file__).resolve().parents[1] / "demo_data/finance/local/finance_workbook/CASA_Txn.csv"
    mine = [r for r in csv.DictReader(sheet.open(encoding="utf-8")) if r["CustomerID"] == "CUST00001"]
    usd = sum(Decimal(r["Amount"]) for r in mine if r["Currency"] == "USD")
    assert usd and usd != sum(Decimal(r["Amount"]) for r in mine)         # the customer has USD and HKD rows
    amount = "CASA_Txn.Amount"
    plan = {**PLAN, "document_definitions": [amount], "period": None}
    month = {"from": "2026-11-01", "to": "2026-11-30"}
    base = dict(definition=amount, entity_keys=["Customers.CustomerID=CUST00001"], period=month, bound="at_least", stated="1")
    out = ds.evaluate([row(unit="USD", **base)], plan, finance)["rows"][0]
    assert abs(Decimal(out["recorded"]) - usd) < Decimal("0.01") and "currency = 'USD'" in out["detail"]["sql"][0] and out["result"] == "met"
    unknown = ds.evaluate([row(unit="$", **base)], plan, finance)["rows"][0]
    assert unknown["result"] == "not comparable" and "unknown currency" in unknown["reason"]
    held = dict(definition=amount, entity_keys=["Accounts.AccountNumber=HK-CA-00032-1"], period={"from": "2026-11-04", "to": "2026-11-06"}, bound="at_least", stated="60000")
    wrong = ds.evaluate([row(unit="USD", **held)], plan, finance)["rows"][0]            # the account is held in HKD: USD is not 0
    assert wrong["result"] == "not comparable" and wrong["recorded"] is None and "USD" in wrong["reason"] and "HKD" in wrong["reason"] and not wrong["note"]
    count = ds.evaluate([row(unit="USD", **{**held, "definition": "CASA_Txn.TransactionID", "aggregate": "count", "stated": "5"})], {**plan, "document_definitions": ["CASA_Txn.TransactionID"]}, finance)["rows"][0]
    assert count["result"] == "not comparable" and "HKD" in count["reason"]
    empty = ds.evaluate([row(unit="USD", **{**held, "period": {"from": "2026-12-01", "to": "2026-12-31"}})], plan, finance)["rows"][0]
    assert (empty["recorded"], empty["result"], empty["gap"]) == ("0", "not met", "60000")      # 0 only when the unfiltered query is empty too
    assert "note" not in empty or "not recorded" not in empty["note"]        # the table has a currency column: no false note
    several = ds.evaluate([row(unit="", **base)], plan, finance)["rows"][0]
    assert several["result"] == "not comparable" and "several currencies" in several["reason"] and "HKD" in several["reason"] and "USD" in several["reason"]
    one_currency = ds.evaluate([row(unit="", **held)], plan, finance)["rows"][0]
    assert one_currency["result"] == "met" and "HKD" in one_currency["note"]


def test_chinese_magnitude_words_show_plain_numbers():
    out = one(45000, stated="4.5万")
    assert (out["recorded"], out["result"], out["gap"]) == ("45000", "met", "0")


def test_a_currency_that_the_selected_rows_do_not_hold_is_not_comparable_and_names_what_they_hold():
    runner = Runner({(QTY, "sum"): 5}, mismatch=["HKD"])
    out = run([row(unit="USD", stated="60000")], runner)["rows"][0]
    assert out["result"] == "not comparable" and out["recorded"] is None and out["note"] == ""
    assert "USD" in out["reason"] and "HKD" in out["reason"]
    out = run([row(unit="", stated="1")], Runner({(QTY, "sum"): 5}, currencies=["HKD", "USD"]))["rows"][0]
    assert out["result"] == "not comparable" and "several currencies" in out["reason"]
    out = run([row(unit="USD", stated="1")], Runner({(QTY, "sum"): 5}, unit="currency amount", currency="USD", currencies=["USD"]))["rows"][0]
    assert out["result"] == "met" and out["note"] == ""          # a currency column exists: never "currency is not recorded"


def test_empty_values_do_not_stop_a_column_of_currency_codes_from_counting():
    assert ds._is_code_column({"USD", "HKD", None, ""}) and not ds._is_code_column({"USD", "12"}) and not ds._is_code_column({None, ""})


# ---------------------------------------------------------------- F3: a key with no join path to the definition's table

DAYS = "Production_Product.DaysToManufacture"


def test_f3_a_key_with_no_join_path_is_dropped_when_the_row_holds_a_key_of_the_definitions_own_table(real):
    plan = {**PLAN, "document_definitions": [DAYS], "period": None}
    mine = row(definition=DAYS, entity_keys=sorted(["Sales_Customer.CustomerID=29781", "Production_Product.ProductID=762"]), period="",
               stated="3", unit="days", bound="at_most", aggregate="none")
    out = ds.evaluate([mine], plan, real)["rows"][0]
    assert (out["recorded"], out["result"], out["gap"], out["gap_direction"]) == ("4", "not met", "1", "over"), out["reason"]
    assert "Sales_Customer.CustomerID=29781" in out["note"] and "Production_Product" not in out["note"]
    assert "customerid" not in out["detail"]["sql"][0].lower()


def test_f3_a_row_with_no_key_on_the_definitions_own_table_is_still_not_computed(real):
    plan = {**PLAN, "document_definitions": [DAYS], "period": "2024"}
    out = ds.evaluate([row(definition=DAYS, entity_keys=["Sales_Customer.CustomerID=29781"], period="", stated="3", unit="days",
                           bound="at_most", aggregate="none")], plan, real)["rows"][0]
    assert out["result"] == "not computed" and not out["note"], (out["status"], out["reason"], out["scope"])


# ---------------------------------------------------------------- review fixes: Chinese date, F3 not too wide

def test_a_date_written_in_chinese_is_compared_as_a_date():
    due = "Sales_SalesOrderHeader.DueDate"
    plan = {**PLAN, "document_definitions": [due], "period": None}
    out = run([row(definition=due, stated="2024年10月25日", bound="equals", aggregate="none", unit="")],
              Runner({(due, "none"): "2024-10-11"}, needs_period=False), plan)["rows"][0]
    assert (out["result"], out["gap"], out["gap_unit"], out["gap_direction"]) == ("differs", "14", "days", "earlier"), out["reason"]
    same = run([row(definition=due, stated="2024年10月11日", bound="equals", aggregate="none", unit="")],
               Runner({(due, "none"): "2024-10-11"}, needs_period=False), plan)["rows"][0]
    assert same["result"] == "agrees"


def test_f3_a_sum_on_a_table_with_a_non_unique_own_key_is_not_widened(real):
    mine = row(entity_keys=sorted(["Sales_SalesOrderDetail.SalesOrderID=57159", "Purchasing_Vendor.BusinessEntityID=1538"]), period=RANGE)
    out = ds.evaluate([mine], PLAN, real)["rows"][0]
    assert out["result"] == "not computed" and not out["note"] and out["recorded"] is None, out["reason"]


def test_f3_a_lookup_whose_own_keys_do_not_pin_one_row_is_not_widened(real):
    plan = {**PLAN, "document_definitions": [DAYS], "period": "2024"}
    mine = row(definition=DAYS, entity_keys=sorted(["Production_Product.Color=Black", "Sales_Customer.CustomerID=29781"]), period="",
               stated="3", unit="days", bound="at_most", aggregate="none")
    out = ds.evaluate([mine], plan, real)["rows"][0]
    assert out["result"] in ("not computed", None) and not out["note"] and out["recorded"] is None


def test_f3_an_ambiguous_placement_is_never_read_as_no_join_path(real, monkeypatch):
    from semantic_pipeline_v2 import answer_path
    from semantic_pipeline_v2.metric_sql import ClarificationNeeded

    def refuse(ctx, base, entities, **kw):
        raise ClarificationNeeded("entity", "x", set(), message="'x' could fill more than one column of T (a, b), so I did not choose.")
    monkeypatch.setattr(answer_path, "_filters", refuse)
    plan = {**PLAN, "document_definitions": [DAYS], "period": None}
    mine = row(definition=DAYS, entity_keys=sorted(["Sales_Customer.CustomerID=29781", "Production_Product.ProductID=762"]), period="",
               stated="3", unit="days", bound="at_most", aggregate="none")
    out = ds.evaluate([mine], plan, real)["rows"][0]
    assert out["result"] == "not computed" and "more than one column" in out["reason"] and not out["note"]
