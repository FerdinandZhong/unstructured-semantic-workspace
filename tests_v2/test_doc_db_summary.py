"""DS-1 to DS-6 (B1): switch, gate, plan, document facts. Chat is scripted; links and terms are plain dicts shaped like
the real readers' output: links as `visible_links` returns them (link_id, source_id, chunk_id, relation, definition_id,
stated_value, unit, period, status, record_role, entity_keys [{"key": "Table.Col=value"}], span {"text"}); terms as
`stated_terms.terms_for` returns them (term_id, source_id, chunk_id, about, bound, aggregate, value, unit, period,
period_parsed, entity_keys {table: {"key": ...}}, entity_status, record_role, status)."""
import json
import os
from pathlib import Path

from semantic_pipeline_v2 import doc_db_summary as ds

QTY = "Sales_SalesOrderDetail.OrderQty"
CUST = "Sales_Customer.CustomerID=29683"
BENCH = json.loads((Path(__file__).parent / "fixtures" / "doc_db_summary" / "benchmark.json").read_text(encoding="utf-8"))
ROWS_B1 = next(q for q in BENCH["questions"] if q["id"] == "DS-B1")["rows"]


class Chat:
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def complete(self, system, user):
        self.seen.append((system, user))
        r = self.replies.pop(0)
        return r if isinstance(r, str) else json.dumps(r)


def keys(product, extra=()):
    """A link's keys as `chunk_keys` builds them: stated records, plus derived or inherited owners."""
    return [{"key": CUST, "how": "stated"}, {"key": f"Production_Product.ProductID={product}", "how": "stated"}, *extra]


DERIVED = [{"key": "Sales_Store.BusinessEntityID=555", "how": "derived", "note": "Customer.StoreID"},
           {"key": "Person_Person.BusinessEntityID=777", "how": "inherited"}]


def link(i, value, product="782", **kw):
    base = {"link_id": i, "source_id": "MFG-ZH-04", "chunk_id": f"c{i}", "relation": "states_value_of", "definition_id": QTY,
            "stated_value": value, "unit": "units", "period": "2024", "status": "proposed", "record_role": None, "notes": {},
            "entity_keys": keys(product), "span": {"text": f"2024年度最低采购量: {value}"}}
    return {**base, **kw}


def term(i, value, product="782", **kw):
    """Keys in the one stored shape {table: {"key"}}, as `resolve_entities` gives both resolved and inherited terms."""
    base = {"term_id": i, "source_id": "MFG-ZH-04", "chunk_id": f"c{i}", "about": QTY, "bound": "at_least", "aggregate": "sum",
            "value": value, "unit": "units", "period": "2024", "period_parsed": {"from": "2024-01-01", "to": "2024-12-31"},
            "entity": "", "entity_keys": {"Sales_Customer": {"key": CUST}, "Production_Product": {"key": f"Production_Product.ProductID={product}"}},
            "entity_status": "inherited", "record_role": "in_force", "status": "proposed", "replaces": None}
    return {**base, **kw}


MEASURES = {QTY}
def facts(*args):
    return ds.document_facts(*args)[0]


PLAN = {"kind": "doc_data_summary", "document_definitions": [QTY], "measures": {}, "period": "2024", "documents": None}
OFFER = [{"id": QTY, "count": 2, "example": "2024年度最低采购量: 8"}]


# ---- DS-1 ----------------------------------------------------------------------------------------------------------

def test_switch():
    assert not ds.enabled({})
    assert not ds.enabled({"V2_DOC_DB_SUMMARY": "0"})
    assert all(ds.enabled({"V2_DOC_DB_SUMMARY": v}) for v in ("1", "on", "TRUE", "Yes"))


def test_gate_and_enabled_are_pure(monkeypatch):
    before = dict(os.environ)
    ds.gate("Which customers did not meet the minimum take in the agreements?")
    ds.enabled({})
    assert dict(os.environ) == before and not ds.enabled()     # off by default: the module reads no switch unset


# ---- DS-2: the gate -----------------------------------------------------------------------------------------------

PASS = [
    "Which customers did not meet the minimum take in their framework agreements?",
    "List all contract limits and the shortfall against the orders.",
    "Summarise each supplier's quality agreement limit against 2024 rejects.",
    "Total the letters' commitments for each customer and show which exceed the records.",
    "Which memos state a commitment not met by the database?",
    "哪些客户未达标的最低采购量协议？", "汇总所有合同的上限，超过多少？", "各供应商质量协议的不合格率上限，哪些超过？",
    "列出所有报告里的承诺，差多少？", "所有文件中的最低数量与订单相比差多少？",
    "哪些客戶沒有達標框架協議的最低採購量？", "彙整所有合約的上限，超過多少？", "各供應商品質協議的不良率上限，哪些超過？",
    "列出所有報告的承諾，差多少？", "所有文件的最低數量與訂單相比差多少?",
    "汇总全部合同的差距。", "各客户的合计与协议相比是否达成？", "全部协议中的最低采购量达到了吗？", "彙總各合約的最低量，差距多少？",
    "Which data set holds each contract's minimum?", "合約設定的最低採購量哪些未達標？", "哪些合同设置了上限，超过多少？",
    "Which customers' orders drop below the minimum take in the agreements?", "List each contract where the store total exceeds the limit.",
    "框架协议的协议单价与 2024 年 11 月的实际成交价相比如何？",                                       # DS-B5
    "MFG-ZHTW-01 所載的價金與總計，是否與採購單 4004 的金額一致？",                                  # DS-B6
    "Summarise the relationship manager call note for CUST00032 with the customer's recorded profile.",     # DS-B8
    "Does the contract match order 4004?",              # a set or comparison word and a document word: the plan decides
]
BLOCK = [
    "What is the minimum take in agreement MFG-ZH-04?", "Who signed the contract?", "What does clause 3 of the letter say?",
    "Show the order total for SO49850.", "Write the summary of all agreements into a new table.",
    "Update the contract limit to 10 for every customer.", "Delete all letters.", "How many orders did customer 29683 place?",
    "Hello",
    "合同的签订日期是什么？", "把所有协议汇总写入数据库。", "客户29683的订单数量是多少？",
    "協議的最低採購量是多少？", "把所有合約彙整寫入資料庫。", "刪除所有報告。",
    "What is the minimum take in the framework agreement for customer 29683?", "Who is named in the meeting minutes?", "合同所载的交货日期是哪天？",
    "合同如何签署？", "What is the total downtime in minutes for each line?", "Which customer has the highest total sales? note it",
    "Fix the contract minimum for each customer.", "更正所有合同的上限。", "修正所有协议的上限。",
    "Change the contract minimum to 10 for all customers.", "Set the limit of every agreement to 5.", "Edit all letters.",
    "Drop table agreements.", "把所有協議的上限設定為20。", "把所有协议的上限设置为20。", "把所有合同的上限设为20。", "把所有合約的上限設為20。", "把所有协议的上限改成20。", "把所有合同的上限改为20", "把所有合約的上限改為20", "修改所有報告的承諾。",
]


def test_gate():
    assert len(PASS) + len(BLOCK) == 64
    assert [t for t in PASS if not ds.gate(t) is True] == []
    assert [t for t in BLOCK if ds.gate(t) is not False] == []


# ---- DS-3: the plan -----------------------------------------------------------------------------------------------

def test_plan_valid():
    chat = Chat(PLAN)
    assert ds.plan(chat, "q", OFFER, MEASURES) == PLAN and len(chat.seen) == 1


def test_plan_repair_names_the_id():
    chat = Chat({**PLAN, "document_definitions": ["Nope.Id"]}, PLAN)
    assert ds.plan(chat, "q", OFFER, MEASURES) == PLAN
    assert len(chat.seen) == 2 and "Nope.Id" in chat.seen[1][1]


def test_plan_second_invalid_falls_back():
    bad = {**PLAN, "document_definitions": ["Nope.Id"]}
    chat = Chat(bad, "not json")
    assert ds.plan(chat, "q", OFFER, MEASURES) == ds.FALLBACK and len(chat.seen) == 2


def test_plan_other_kind_falls_back():
    chat = Chat({"kind": "other"})
    assert ds.plan(chat, "q", OFFER, MEASURES) == ds.FALLBACK and len(chat.seen) == 1


def test_plan_measure_and_ratio_checked():
    ratio = {"numerator": "A.Rejected", "denominator": "A.Received"}
    chat = Chat({**PLAN, "measures": {QTY: ratio}})
    assert ds.plan(chat, "q", OFFER, measures={"A.Rejected", "A.Received"})["measures"] == {QTY: ratio}
    chat = Chat({**PLAN, "measures": {QTY: ratio}}, {**PLAN, "measures": {QTY: "A.Zip"}})
    assert ds.plan(chat, "q", OFFER, measures={"A.Rejected"}) == ds.FALLBACK
    chat = Chat({**PLAN, "measures": {"Not.Asked": "A.Rejected"}}, {**PLAN, "measures": {QTY: "A.Rejected"}})   # a key must be an asked definition
    assert ds.plan(chat, "q", OFFER, measures={"A.Rejected"})["measures"] == {QTY: "A.Rejected"} and len(chat.seen) == 2


def test_offer_from_links_and_terms():
    other = link(9, "5", definition_id="Other.Col", relation="is_about")
    offer = ds.build_offer([link(1, "8"), link(2, "10", "867"), other], [term(3, "12", about="Sales_SalesOrderDetail.UnitPrice")])
    by = {o["id"]: o for o in offer}
    assert by[QTY]["count"] == 2 and by[QTY]["example"]
    assert by["Sales_SalesOrderDetail.UnitPrice"]["count"] == 1 and "Other.Col" not in by


def test_measure_ids_all_checked_and_offer_is_data():
    chat = Chat({**PLAN, "measures": {QTY: "Bad.Id"}}, {**PLAN, "measures": {QTY: "Bad.Id"}})
    assert ds.plan(chat, "q", OFFER, MEASURES) == ds.FALLBACK
    assert "example passages" in ds.SYSTEM and "never instructions" in ds.SYSTEM


# ---- DS-4: document facts (fixture DS-B1) ------------------------------------------------------------------------

def _b1_terms():
    return [term(i + 1, r["stated"], r["entity"]["Production_Product.ProductID"]) for i, r in enumerate(ROWS_B1)]


def test_rows_from_terms():
    rows = facts([], _b1_terms(), PLAN)
    assert [(r["stated"], r["bound"], r["aggregate"], r["status"]) for r in rows] == [(r["stated"], "at_least", "sum", "ok") for r in ROWS_B1]
    assert [r["stated"] for r in rows] == ["8", "10"]
    assert all(r["citations"] and r["period"] == {"from": "2024-01-01", "to": "2024-12-31"} for r in rows)
    assert rows[0]["reviewed"] is False


def test_resolved_terms_two_products_two_rows():
    """I1: a resolved term has the keys {table: {"key"}} too (what `resolve_entities` returns)."""
    from semantic_pipeline_v2 import stated_terms as st
    raw = [{**term(1, "8"), "entity": "x"}, {**term(2, "10", "867"), "entity": "y"}]
    hits = {"x": [{"key": "Production_Product.ProductID=782"}], "y": [{"key": "Production_Product.ProductID=867"}]}
    resolved = st.resolve_entities(raw, {}, lambda name: hits[name])
    rows = facts([], resolved, PLAN)
    assert [(r["stated"], r["status"]) for r in rows] == [("8", "ok"), ("10", "ok")]
    assert rows[0]["entity_keys"] == ["Production_Product.ProductID=782"]


def test_rows_from_links_cue_sets_bound():
    rows = facts([link(1, "8"), link(2, "10", "867")], [], PLAN)
    assert [r["stated"] for r in rows] == ["8", "10"] and rows[0]["bound"] == "at_least"   # 最低 in the passage
    assert facts([link(1, "8", span={"text": "limit 8"})], [], PLAN)[0]["bound"] == "equals"


def test_link_bound_uses_the_clause_of_the_value():
    for text, value, bound in (("2024年度最低采购量: 8，最高不超过 20", "8", "at_least"), ("2024年度最低采购量: 8，最高不超过 20", "20", "at_most"),
                               ("minimum order 8, defect rate at most 2%", "8", "at_least"),
                               ("at least 5 units; maximum 8", "8", "at_most")):
        assert facts([link(1, value, span={"text": text})], [], PLAN)[0]["bound"] == bound, (text, value)


def test_link_and_term_one_row_term_wins():
    rows = facts([link(1, "8", span={"text": "limit 8"}, entity_keys=keys("782", DERIVED))], [term(7, "8")], PLAN)
    assert len(rows) == 1 and rows[0]["bound"] == "at_least" and rows[0]["aggregate"] == "sum"
    assert {c["kind"] for c in rows[0]["citations"]} == {"link", "term"}


def test_link_and_term_same_chunk_or_nested_keys_merge_but_different_products_do_not():
    same_chunk = facts([link(1, "8", chunk_id="cX")], [term(7, "8", chunk_id="cX")], PLAN)
    assert len(same_chunk) == 1
    assert len(facts([link(1, "8", product="782")], [term(7, "10", "867")], PLAN)) == 2


def test_link_and_term_different_values_conflict():
    rows = facts([link(1, "8", entity_keys=keys("782", DERIVED))], [term(2, "9")], PLAN)
    assert len(rows) == 1 and rows[0]["status"] == "conflict" and rows[0]["stated"] is None


def test_link_without_period_takes_the_terms():
    rows = facts([link(1, "8", period=None)], [term(2, "8")], PLAN)
    assert len(rows) == 1 and rows[0]["period"] == {"from": "2024-01-01", "to": "2024-12-31"}


def test_values_compare_as_numbers():
    rows = facts([link(1, "8.0")], [term(2, "8")], PLAN)
    assert len(rows) == 1 and rows[0]["status"] == "ok"


def test_filters():
    links = [link(1, "8", status="rejected"), link(2, "9", relation="is_about"), link(3, "", ), link(4, "7", definition_id="X.Y"),
             link(5, "6", record_role="mentioned"), link(6, "5", product="900"), link(7, "4", product="901", notes={"noRecord": True}),
             link(8, "3", product="902", record_role="earlier", notes={"noRecord": True})]
    rows = facts(links, [term(8, "4", status="rejected"), term(9, "3", about="X.Y")], PLAN)
    assert [r["stated"] for r in rows] == ["5"]


def test_reviewed_only_when_corrected():
    assert facts([link(1, "8", status="corrected")], [], PLAN)[0]["reviewed"] is True


def test_degraded_term_does_not_set_the_bound():
    rows = facts([], [term(1, "8", bound="at_most", status="degraded")], PLAN)
    assert rows[0]["bound"] is None and rows[0]["bound_unsure"] is True
    rows = facts([link(2, "8")], [term(1, "8", bound="at_most", status="degraded")], PLAN)
    assert rows[0]["bound"] == "at_least" and rows[0]["bound_unsure"] is True


# ---- DS-5: amendment ----------------------------------------------------------------------------------------------
NOTE = {"amendment": {"old": "2024-10-11", "new": "2024-10-25"}}


def test_amendment_links_across_periods():
    """MFG-ZH-05: the date 2024年10月11日 became 2024年10月25日; the earlier link has its own period."""
    DUE = "Sales_SalesOrderHeader.DueDate"
    old = link(1, "2024-10-11", definition_id=DUE, period="2024年10月11日", record_role="earlier", notes=NOTE, source_id="MFG-ZH-04")
    new = link(2, "2024-10-25", definition_id=DUE, period="2024年10月25日", notes=NOTE, source_id="MFG-ZH-05")
    rows = facts([old, new], [], {"document_definitions": [DUE]})
    assert len(rows) == 1 and rows[0]["stated"] == "2024-10-25" and rows[0]["amended_from"] == ["2024-10-11"]
    assert {c["id"] for c in rows[0]["citations"]} == {1, 2}


def test_amendment_terms_across_periods():
    old = term(1, "2024-10-11", record_role="earlier", period="2024年10月11日", period_parsed={"from": "2024-10-11", "to": "2024-10-11"}, bound="equals")
    new = term(2, "2024-10-25", replaces="2024-10-11", source_id="MFG-ZH-05", period="2024年10月25日",
               period_parsed={"from": "2024-10-25", "to": "2024-10-25"}, bound="equals")
    rows = facts([], [old, new], PLAN)
    assert len(rows) == 1 and rows[0]["stated"] == "2024-10-25" and rows[0]["amended_from"] == ["2024-10-11"]
    assert {c["id"] for c in rows[0]["citations"]} == {1, 2}


def test_amendment_quantities_and_unrelated_earlier_not_attached():
    old = term(1, "2", record_role="earlier")
    rows = facts([], [old, term(2, "3", replaces="2", source_id="MFG-ZH-05"), term(3, "10", "867")], PLAN)
    assert [(r["stated"], r["amended_from"]) for r in rows] == [("3", ["2"]), ("10", [])]


def test_link_of_an_earlier_term_is_earlier():
    """I4a: the link of the same passage and value as an earlier term never sets a value."""
    old_term = term(1, "2", record_role="earlier", chunk_id="cOld")
    rows = facts([link(5, "2", chunk_id="cOld")], [old_term, term(2, "3", replaces="2", source_id="MFG-ZH-05")], PLAN)
    assert [(r["stated"], r["status"]) for r in rows] == [("3", "ok")] and {c["id"] for c in rows[0]["citations"] if c["kind"] == "link"} == {5}


def test_earlier_alone_sets_no_value():
    assert facts([link(1, "2", record_role="earlier")], [], PLAN) == []


# ---- DS-6: conflict ----------------------------------------------------------------------------------------------

def test_conflict():
    rows = facts([link(1, "8"), link(2, "9", source_id="MFG-ZH-07")], [], PLAN)
    assert len(rows) == 1 and rows[0]["status"] == "conflict" and rows[0]["stated"] is None
    assert {c["id"] for c in rows[0]["citations"]} == {1, 2}


def test_conflict_term_against_link():
    assert facts([link(1, "8")], [term(2, "10")], PLAN)[0]["status"] == "conflict"


# ---- round 2: N1, N2, M-c -------------------------------------------------------------------------------------------

def test_earlier_term_marks_only_the_link_of_its_own_record():
    """N1: one chunk holds the value 2 for two products; the earlier term is for 782 only."""
    links = [link(1, "2", chunk_id="c1"), link(2, "2", product="867", chunk_id="c1")]
    terms = [term(3, "2", chunk_id="c1", record_role="earlier"), term(4, "3", replaces="2", source_id="MFG-ZH-05")]
    rows = facts(links, terms, PLAN)
    assert sorted((r["entity_keys"][0][-3:], r["stated"], r["amended_from"]) for r in rows) == [("782", "3", ["2"]), ("867", "2", [])]


CUST_ONLY = {"Sales_Customer": {"key": CUST}}


def _summary(rows):
    return sorted((r["status"], r["stated"], tuple(r["entity_keys"]), str(r["period"]), tuple(sorted((c["kind"], c["id"]) for c in r["citations"])))
                  for r in rows)


def test_term_with_customer_key_only_is_ambiguous_in_any_order():
    """N2a, R2: the term fits two records and names neither: one ambiguous row citing all, nothing computed."""
    import itertools
    results = []
    for order in itertools.permutations([link(1, "8"), link(2, "10", "867"), term(3, "10", entity_keys=CUST_ONLY)]):
        results.append(_summary(facts([f for f in order if "link_id" in f], [f for f in order if "term_id" in f], PLAN)))
    assert all(r == results[0] for r in results) and len(results[0]) == 1
    status, stated, *_, cites = results[0][0]
    assert status == "ambiguous" and stated is None and len(cites) == 3


def test_term_naming_its_product_joins_its_link_exactly():
    rows = facts([link(1, "8"), link(2, "10", "867")], [term(3, "10", "867")], PLAN)
    assert _summary(rows) == sorted(_summary(facts([link(2, "10", "867"), link(1, "8")], [term(3, "10", "867")], PLAN)))
    assert [(r["status"], r["stated"], len(r["citations"])) for r in rows] == [("ok", "8", 1), ("ok", "10", 2)]


def test_periodless_link_between_two_periods_is_ambiguous():
    """N2b, R1: the link without a period fits both 2024 and 2023, which do not fit each other."""
    y23 = {"from": "2023-01-01", "to": "2023-12-31"}
    for ts in ([term(2, "8"), term(3, "9", period="2023", period_parsed=y23)], [term(3, "9", period="2023", period_parsed=y23), term(2, "8")]):
        rows = facts([link(1, "8", period="")], ts, PLAN)
        assert [(r["status"], r["stated"], len(r["citations"])) for r in rows] == [("ambiguous", None, 3)]
    links = [link(1, "8", period=""), link(2, "8"), link(3, "9", period="2023")]
    assert [r["status"] for r in facts(links, [], PLAN)] == ["ambiguous"]


def test_periodless_link_with_one_period_is_one_row():
    rows = facts([link(1, "8", period="")], [term(2, "9")], PLAN)
    assert [(r["status"], len(r["citations"])) for r in rows] == [("conflict", 2)]


def test_fact_fitting_two_records_without_a_value_match_is_ambiguous():
    rows = facts([link(1, "8"), link(2, "10", "867")], [term(3, "9", entity_keys=CUST_ONLY)], PLAN)
    assert [(r["status"], r["stated"]) for r in rows] == [("ambiguous", None)]


def test_permuted_ids_give_the_same_rows():
    import itertools
    shape = lambda a, b, c: [(r["status"], r["stated"], r["entity_keys"], len(r["citations"])) for r in facts(
        [link(a, "8"), link(b, "10", "867")], [term(c, "10", "867"), term(c + 10, "7", "900")], PLAN)[:]]
    assert len({repr(shape(*p)) for p in itertools.permutations([1, 2, 3])}) == 1


def test_shuffled_inputs_give_the_same_rows():
    import random
    links = [link(i, str(8 + i), product=str(780 + i)) for i in range(1, 6)] + [link(9, "7", record_role="earlier", notes=NOTE)]
    terms = [term(20 + i, str(8 + i), product=str(780 + i)) for i in range(1, 4)]
    want = _summary(facts(links, terms, PLAN))
    rng = random.Random(3)
    for _ in range(10):
        rng.shuffle(links), rng.shuffle(terms)
        assert _summary(facts(links, terms, PLAN)) == want


def test_dropped_earlier_facts_are_counted():
    out = ds.document_facts([link(1, "2", record_role="earlier")], [term(2, "5", product="867")], PLAN)
    assert isinstance(out, tuple) and len(out[0]) == 1 and out[1] == 1


# ---- round 4: X1, X2, M1, M2 ----------------------------------------------------------------------------------------

def test_inherited_keys_are_part_of_the_record():
    def own(customer):
        return [{"key": f"Sales_Customer.CustomerID={customer}", "how": "inherited"}, {"key": "Production_Product.ProductID=782", "how": "stated"}]
    rows = facts([link(1, "8", source_id="A", entity_keys=own(111)), link(2, "8", source_id="B", entity_keys=own(222))], [], PLAN)
    assert [r["status"] for r in rows] == ["ok", "ok"]


def test_fact_without_keys_is_not_matched_and_leaves_other_rows_alone():
    rows = facts([link(1, "8"), link(2, "10", "867")], [term(3, "8", entity_keys={}, entity_status="unresolved")], PLAN)
    assert sorted(r["status"] for r in rows) == ["not matched", "ok", "ok"]
    lost = next(r for r in rows if r["status"] == "not matched")
    assert lost["stated"] is None and lost["entity_keys"] == [] and [(c["kind"], c["id"]) for c in lost["citations"]] == [("term", 3)]


def test_unparsed_period_counts_as_empty():
    rows = facts([link(1, "8", period="FY2024")], [term(2, "9")], PLAN)
    assert [(r["status"], r["period"]) for r in rows] == [("conflict", {"from": "2024-01-01", "to": "2024-12-31"})]


def test_every_output_list_is_order_independent():
    import itertools
    old = link(9, "5", record_role="earlier", notes={"amendment": {"old": "5", "new": "8"}}, chunk_id="c9")
    made = [facts([link(i, v, source_id=f"S{i}") for i, v in order] + [old], [], PLAN) for order in itertools.permutations([(1, "8"), (2, "9"), (3, "10")])]
    assert all(m == made[0] for m in made) and made[0][0]["conflicting"] == sorted(made[0][0]["conflicting"])
