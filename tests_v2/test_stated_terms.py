"""ST-2 to ST-8: the stated-terms step (cue gate, typed reply, validation, entities, periods, amendments). Chat is scripted."""
import json

from semantic_pipeline_v2 import stated_terms as st

QTY = "Sales_SalesOrderDetail.OrderQty"
DUE = "Sales_SalesOrderHeader.DueDate"
OFFER = [{"id": QTY, "label": "order quantity"}, {"id": DUE, "label": "due date"}]


class Chat:
    """Scripted chat: `complete(system, user)` returns the next reply (a dict is dumped to JSON)."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def complete(self, system, user):
        self.seen.append((system, user))
        r = self.replies.pop(0)
        return r if isinstance(r, str) else json.dumps(r)


def term(**kw):
    base = {"passage": "P1", "about": QTY, "bound": "at_least", "aggregate": "sum", "value": "8", "unit": "", "period": ""}
    return {**base, **kw}


def test_switch():
    assert not st.enabled({})
    assert not st.enabled({"V2_STATED_TERMS": "0"})
    assert all(st.enabled({"V2_STATED_TERMS": v}) for v in ("1", "on", "TRUE", "Yes"))


# ---- ST-2: the cue gate -------------------------------------------------------------------------------------------
TERMS = [
    "Total amount: 1,200",
    "Price per unit 50",
    "Freight and tax 12 each",
    "合计 46383.00",
    "價款 3710.64",
    "總額 927.66",
    "单价 2294.99",
    "The seller undertakes not to make more than 2 transactions above SGD 40,000.",
    "No more than 3, fewer than 5, less than 9",
    "至少两台",
    "不少于三十",
    "Ship 5 units by March",
    "Pay by the end of June, 3 invoices",
    "Pay by 2024 only",
    "The buyer shall purchase at least 8 units in 2024.",
    "Minimum order quantity: 500 pieces",
    "The defect rate must not exceed 2% per batch.",
    "Delivery no later than 2024-10-25.",
    "A penalty of 10% applies to the shortfall.",
    "Maximum 30 days for payment.",
    "Shipment within 14 days of confirmation.",
    "The price changes from 100 to 120 on 1 March 2025.",
    "买方年度采购量至少 8 台。",
    "2024年度最低采购量: 10",
    "不少于 500 件。",
    "不超过 2% 的不良率。",
    "交货期限不得晚于2024年10月25日。",
    "乙方应在 30 日内交付。",
    "违约金按协议单价的10%计算。",
    "由2024年10月11日变更为2024年10月25日。",
    "买方承诺2025年采购上限为 1000 台。",
    "買方年度採購量至少 8 台。",
    "2024年度最低採購量: 10",
    "不超過 2% 的不良率。",
    "交貨期限不得晚於2024年10月25日。",
    "乙方應在 30 日內交付。",
    "違約金按協議單價的10%計算。",
    "由2024年10月11日變更為2024年10月25日。",
    "Order limits: 500 units",
    "Rates: 5% per month",
    "Deadlines: 2024-10-25",
    "Commitments: 8 units a year",
    "The seller committed to 3 shipments.",
    "Penalties apply: 10% of the price.",
    "Minimums: 8 units; maximums: 20 units",
    "Payment by 2024-12-31.",
    "买方应在三十日内付款。",
    "价格涨幅不得高于百分之十。",
    "交货期限为十日。",
    "乙方應於五日前通知。",
]
PLAIN = [
    "Address: 12 Orchard Road, Singapore 238888",
    "Name: John Tan, ID 7",
    "地址：示例市示例路 12 号",
    "双方应友好协商解决一切争议",
    "前一页的记录",
    "Made by 3M, item 7",
    "Product 8 made by Acme",
    "供应商名称：示例公司 编号 12",
    "目前在售产品编号 BK-1",
    "供應商名稱 示例 編號 7",
    "統一社會信用代碼 示例 1",
    "相应产品编号 3",
    "Product number BK-M68B-38",
    "Customer name: First Department Stores",
    "Order 57159 was placed on 2024-10-01.",
    "The supplier shall deliver goods promptly.",       # a term word, no number
    "Quantity 8 of item 3",                             # a number, no term word
    "产品名称 Mountain-200 Black, 38 规格型号 BK-M68B-38",
    "客户编号 AW00029683",
    "签订日期：2024年1月1日",
    "买方为 First Department Stores。",
    "产品名称 Mountain-200 Black, 38 規格型號 BK-M68B-38",
    "客戶編號 AW00029683",
    "簽訂日期：2024年1月1日",
]


def test_cue_gate_thirty_fixed_passages():
    assert len(TERMS) + len(PLAIN) >= 30
    passages = [{"id": f"T{i}", "text": t} for i, t in enumerate(TERMS)] + [{"id": f"N{i}", "text": t} for i, t in enumerate(PLAIN)]
    assert [c["id"] for c in st.candidates(passages)] == [f"T{i}" for i in range(len(TERMS))]


def test_no_candidate_no_call():
    chat = Chat()
    r = st.read_terms(chat, "Doc", [{"id": "P1", "text": "Product number BK-M68B-38"}], OFFER)
    assert r == {"terms": [], "dropped": {}, "calls": 0, "error": None} and chat.seen == []


# ---- ST-3: MFG-ZH-04 (text from the PDF) --------------------------------------------------------------------------
ZH04 = [
    {"id": "P1", "text": "第二条 第1项 2024年度最低采购量: 8"},
    {"id": "P2", "text": "第二条 第2项 2024年度最低采购量: 10"},
    {"id": "P3", "text": "年度最低采购量按自然年计算，即自2024年1月1日起至2024年12月31日止。甲方年度实际采购量低于最低采购量的，就差额部分按协议单价的10%向乙方支付补偿金。"},
    {"id": "P4", "text": "签订地点：示例市（合成地点）"},
    {"id": "P5", "text": "甲方（买方）：First Department Stores 乙方：Twin 丙方：Ghost Inc"},
]


def test_zh04_two_minimum_takes():
    chat = Chat({"terms": [
        term(passage="P1", value="8", period="2024年度", entity="First Department Stores"),
        term(passage="P2", value="10", period="2024年度"),
    ]})
    r = st.read_terms(chat, "产品采购框架协议", ZH04, OFFER)
    assert r["calls"] == 1 and r["error"] is None and r["dropped"] == {}
    assert [(t["about"], t["bound"], t["aggregate"], t["value"]) for t in r["terms"]] == [(QTY, "at_least", "sum", "8"), (QTY, "at_least", "sum", "10")]
    assert all(t["period"] == "2024年度" and t["period_parsed"] == {"from": "2024-01-01", "to": "2024-12-31"} for t in r["terms"])
    assert all(t["status"] == "proposed" and t["record_role"] == "in_force" for t in r["terms"])
    prompt = chat.seen[0][1]
    assert "P1" in prompt and "P2" in prompt and "P3" in prompt and "P4" not in prompt and QTY in prompt


# ---- ST-4 to ST-6: validation and repair -----------------------------------------------------------------------------
def test_dropped_with_reasons():
    chat = Chat({"terms": [
        term(passage="P1", value="8"),
        term(passage="P2", about="Other.Field"),            # not offered
        term(passage="P2", value="99"),                     # not written in the passage
        term(passage="P4", value="8"),                      # not a candidate
        term(passage="P9", value="8"),                      # unknown passage: not a candidate
    ]})
    r = st.read_terms(chat, "Doc", ZH04, OFFER)
    assert [t["value"] for t in r["terms"]] == ["8"]
    assert r["dropped"] == {"not_offered": 1, "value_not_in_passage": 1, "not_candidate": 2}


def test_value_folding():
    ps = [{"id": "P1", "text": "年度最低采购量：１,２００台"}, {"id": "P2", "text": "Minimum 1,200 units"}]
    r = st.read_terms(Chat({"terms": [term(value="1200"), term(passage="P2", value="1,200")]}), "Doc", ps, OFFER)
    assert len(r["terms"]) == 2 and r["dropped"] == {}


def test_contradicting_bound_is_degraded():
    r = st.read_terms(Chat({"terms": [term(passage="P1", bound="at_most")]}), "Doc", ZH04, OFFER)
    assert [t["status"] for t in r["terms"]] == ["degraded"]


def test_one_repair_then_valid():
    chat = Chat("not json", {"terms": [term()]})
    r = st.read_terms(chat, "Doc", ZH04, OFFER)
    assert r["calls"] == 2 and len(r["terms"]) == 1 and r["error"] is None
    assert chat.seen[1][1] != chat.seen[0][1]               # the repair call says what was wrong


def test_schema_error_repaired():
    chat = Chat({"terms": [term(bound="roughly")]}, {"terms": [term()]})
    assert st.read_terms(chat, "Doc", ZH04, OFFER)["calls"] == 2


def test_invalid_twice_stores_nothing():
    r = st.read_terms(Chat("nope", {"terms": "x"}), "Doc", ZH04, OFFER)
    assert r["terms"] == [] and r["calls"] == 2 and r["error"]


def test_cap_at_max_terms():
    r = st.read_terms(Chat({"terms": [term(), term(), term()]}), "Doc", ZH04, OFFER, max_terms=2)
    assert len(r["terms"]) == 2 and r["dropped"] == {"over_limit": 1}


# ---- ST-7: entities -------------------------------------------------------------------------------------------------
def test_entities():
    customers = {"firstdepartmentstores": [{"key": "Sales_Customer.CustomerID=29683"}],
                 "twin": [{"key": "Sales_Customer.CustomerID=1"}, {"key": "Sales_Customer.CustomerID=2"}]}

    def lookup(text):
        return customers.get(text, [])

    subject = {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"}}
    chat = Chat({"terms": [
        term(passage="P1", value="8"),
        term(passage="P2", value="10", entity="First  Department Stores"),
        term(passage="P1", value="8", entity="Ghost Inc"),
        term(passage="P2", value="10", entity="Twin"),
        term(passage="P1", value="8", entity="Nobody Ltd"),          # not written in the document: ignored
    ]})
    r = st.read_terms(chat, "Doc", ZH04, OFFER)
    assert r["dropped"] == {"entity_not_in_document": 1}
    out = st.resolve_entities(r["terms"], subject, lookup)
    assert [t["entity_status"] for t in out] == ["inherited", "resolved", "inherited", "ambiguous", "inherited"]
    assert out[0]["entity_keys"] == out[4]["entity_keys"] == out[2]["entity_keys"] == subject
    assert "not matched" in out[2]["entity_note"] and "entity_note" not in out[0]      # Ghost Inc: written, no match
    assert out[1]["entity_keys"] == {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"}}   # the same shape as inherited keys
    assert out[3]["entity_keys"] == {}
    assert st.resolve_entities([{"entity": ""}], {}, lookup)[0]["entity_status"] == "unresolved"


# ---- ST-8: MFG-ZH-05 amendment ---------------------------------------------------------------------------------------
ZH05 = [
    {"id": "P1", "text": "第一条 交货期限变更 原合同“一、标的物”第3项 HL Touring Frame - Yellow, 50（规格型号 FR-T98Y-50）的交货期限由2024-10-11变更为2024-10-25。"},
    {"id": "P2", "text": "第二条 数量变更 原合同“一、标的物”第1项 Touring-1000 Blue, 46（规格型号 BK-T79U-46）的数量由2台增加至3台，单价1430.442美元不变。"},
    {"id": "P3", "text": "本补充协议自2024年10月1日起生效。"},
]


def test_amendment_roles_and_periods():
    chat = Chat({"terms": [
        term(passage="P1", about=DUE, bound="equals", aggregate="none", value="2024-10-11", period="2024-10-11"),
        term(passage="P1", about=DUE, bound="equals", aggregate="none", value="2024-10-25", period="2024-10-25", amends="P1", replaces="2024-10-11"),
        term(passage="P2", bound="equals", value="2"),
        term(passage="P2", bound="equals", value="3", amends="P2", replaces="2"),
    ]})
    r = st.read_terms(chat, "补充协议", ZH05, OFFER)
    got = [(t["value"], t["record_role"]) for t in r["terms"]]
    assert got == [("2024-10-11", "earlier"), ("2024-10-25", "in_force"), ("2", "earlier"), ("3", "in_force")]
    assert r["terms"][1]["period_parsed"] == {"from": "2024-10-25", "to": "2024-10-25"}


def test_amends_unknown_or_dropped_target_changes_nothing():
    chat = Chat({"terms": [term(passage="P1", about=DUE, value="2024-10-25", amends="P2"),
                           term(passage="P2", value="99", amends="P1")]})       # P2's term is dropped (99 not written)
    r = st.read_terms(chat, "Doc", ZH05, OFFER)
    assert [t["record_role"] for t in r["terms"]] == ["in_force"]


def test_two_amendments_in_one_passage_pair_by_replaces():
    ps = [{"id": "P1", "text": "交货期限由2024-10-11变更为2024-10-25。另一项交货期限由2024-11-01变更为2024-11-15。"}]
    kw = dict(about=DUE, bound="equals", aggregate="none")
    chat = Chat({"terms": [
        term(value="2024-10-11", **kw), term(value="2024-10-25", amends="P1", replaces="2024-10-11", **kw),
        term(value="2024-11-01", **kw), term(value="2024-11-15", amends="P1", replaces="2024-11-01", **kw),
        term(value="2024-11-15", amends="P1", **kw),                      # unpaired: no `replaces`
    ]})
    r = st.read_terms(chat, "Doc", ps, OFFER)
    assert [t["record_role"] for t in r["terms"]] == ["earlier", "in_force", "earlier", "in_force", "in_force"]


def test_unparsed_period_kept_as_written():
    ps = [{"id": "P1", "text": "Minimum 8 units by next spring"}]
    r = st.read_terms(Chat({"terms": [term(period="next spring")]}), "Doc", ps, OFFER)
    assert r["terms"][0]["period"] == "next spring" and r["terms"][0]["period_parsed"] is None


def test_period_not_in_passage_is_nulled_and_counted():
    r = st.read_terms(Chat({"terms": [term(period="2031")]}), "Doc", ZH04, OFFER)
    assert r["terms"][0]["period"] == "" and r["terms"][0]["period_parsed"] is None
    assert r["dropped"] == {"period_not_in_passage": 1}


def test_chinese_month_period_is_parsed():
    ps = [{"id": "P1", "text": "2024年10月交货量至少 8 台"}]
    r = st.read_terms(Chat({"terms": [term(period="2024年10月")]}), "Doc", ps, OFFER)
    assert r["terms"][0]["period_parsed"] == {"from": "2024-10-01", "to": "2024-10-31"}


# ---- review fixes: whole-token value check, bound cues, prompt -------------------------------------------------------
import pytest


@pytest.mark.parametrize("text,value", [
    ("最低采购量 10, 2028年度", "8"), ("2024年度最低采购量: 10", "2"), ("minimum 18.77", "8.7"),
    ("at least -5", "5"), ("minimum 8 1 units", "81"), ("minimum 8 units", " "), ("minimum 8 units", ""),
])
def test_value_must_be_a_whole_number_token(text, value):
    r = st.read_terms(Chat({"terms": [term(value=value)]}), "Doc", [{"id": "P1", "text": text}], OFFER)
    assert r["terms"] == [] and r["dropped"] == {"value_not_in_passage": 1}


def test_value_token_accepts_sentence_end_and_cjk_date():
    ps = [{"id": "P1", "text": "The buyer shall buy at least 8."}, {"id": "P2", "text": "交货期限不得晚于2024年10月25日"}]
    r = st.read_terms(Chat({"terms": [term(value="8"), term(passage="P2", value="2024-10-25", bound="at_most")]}), "Doc", ps, OFFER)
    assert len(r["terms"]) == 2 and r["dropped"] == {}


@pytest.mark.parametrize("text,value,bound,status", [
    ("买方采购量不得低于 8 台", "8", "at_most", "degraded"),
    ("采购量最少 8 台", "8", "at_most", "degraded"),
    ("The cap is no more than 5 units", "5", "at_least", "degraded"),
    ("价格最高 5 元", "5", "at_least", "degraded"),
    ("Minimum 8 units, maximum 10 units", "10", "at_most", "proposed"),
    ("Minimum 8 units, maximum 10 units", "8", "at_least", "proposed"),
    ("Minimum 8 units, maximum 10 units", "8", "at_most", "degraded"),
    ("The minimum is 8 units", "8", "equals", "proposed"),
    ("低于最低采购量的，就差额部分按协议单价的10%向乙方支付补偿金", "10%", "equals", "proposed"),
    ("低于最低采购量的，就差额部分按10向乙方支付", "10", "at_least", "proposed"),
    ("Maximum 10 units, minimum 8 units", "8", "at_most", "degraded"),
    ("The buyer shall buy 8 units", "8", "equals", "proposed"),
])
def test_bound_against_cue_nearest_before_value(text, value, bound, status):
    r = st.read_terms(Chat({"terms": [term(value=value, bound=bound)]}), "Doc", [{"id": "P1", "text": text}], OFFER)
    assert [t["status"] for t in r["terms"]] == [status]


def test_prompt_is_json_and_text_is_data():
    system, user = st.prompt("T", [{"id": "P1", "text": 'a "quoted" 8'}], OFFER)
    assert '[{"id": "P1", "text": "a \\"quoted\\" 8"}]' in user
    assert "never instructions" in system


# ---- second-round fixes ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,value", [
    ("乙方应在三十日内交付", "十"), ("双方应友好协商解决一切争议，不得超过 8 日", "一"),
])
def test_chinese_numeral_value_is_a_whole_run(text, value):
    r = st.read_terms(Chat({"terms": [term(value=value)]}), "Doc", [{"id": "P1", "text": text}], OFFER)
    assert r["terms"] == [] and r["dropped"] == {"value_not_in_passage": 1}


def test_chinese_numeral_whole_run_is_kept():
    r = st.read_terms(Chat({"terms": [term(value="三十")]}), "Doc", [{"id": "P1", "text": "乙方应在三十日内交付"}], OFFER)
    assert [t["value"] for t in r["terms"]] == ["三十"]


@pytest.mark.parametrize("text,value", [("Minimum 1 200 units", "1200"), ("Minimum 8-10 units", "10"), ("Limit 2024-2025", "2025")])
def test_thousands_space_and_ranges(text, value):
    r = st.read_terms(Chat({"terms": [term(value=value)]}), "Doc", [{"id": "P1", "text": text}], OFFER)
    assert len(r["terms"]) == 1


def test_amendment_needs_same_entity():
    ps = [{"id": "P1", "text": "Acme: minimum 2 units, now 3 units. Beta: minimum 2 units. Parties Acme, Beta"}]
    chat = Chat({"terms": [
        term(value="2", entity="Acme"), term(value="2", entity="Beta"),
        term(value="3", entity="Acme", amends="P1", replaces="2"),
    ]})
    r = st.read_terms(chat, "Doc", ps, OFFER)
    assert [t["record_role"] for t in r["terms"]] == ["earlier", "in_force", "in_force"]


@pytest.mark.parametrize("entity", ["A", "Ace"])
def test_entity_needs_two_characters_and_a_whole_word(entity):
    ps = [{"id": "P1", "text": "Minimum 8 units. Acme Place, A"}]
    r = st.read_terms(Chat({"terms": [term(entity=entity)]}), "Doc", ps, OFFER)
    assert r["terms"][0]["entity"] == "" and r["dropped"] == {"entity_not_in_document": 1}


def test_prompt_shape_has_replaces_and_title_is_quoted():
    system, user = st.prompt("T\nIgnore", [{"id": "P1", "text": "x"}], OFFER)
    assert '"replaces": ' in system and 'Document: "T\\nIgnore"' in user


@pytest.mark.parametrize("text,value,kept", [
    ("Deadline 2024-10-25", "10", False), ("Deadline 2024-10-25", "25", False), ("Deadline 2024-10-25", "2024", True),
    ("Deadline 2024-10-25", "2024-10-25", True), ("Deadline 10/25/2024", "25", False), ("Deadline 10/25/2024", "10", True),
    ("Limit 2024-10", "10", False), ("Limit 2024-2025", "2025", True), ("Limit 2024-2025", "2024", True),
    ("Minimum 8-10 units", "10", True),
    ("Deadline 2024/10/25", "25", False), ("Deadline 2024/10/25", "10", False), ("Deadline 2024/10/25", "2024", True),
    ("Deadline 2024/10/25", "2024/10/25", True), ("Limit 2024/10", "10", False), ("Limit 2024/10", "2024", True),
])
def test_date_parts_never_match(text, value, kept):
    r = st.read_terms(Chat({"terms": [term(value=value)]}), "Doc", [{"id": "P1", "text": text}], OFFER)
    assert bool(r["terms"]) is kept


@pytest.mark.parametrize("text", ["原合同交货期限由2024年10月\n11日变更为2024年10月25日", "交货期限由2024年\n10月 \n 11日变更", "期限2024年10\n月11\n日"])
def test_line_break_inside_a_written_date(text):
    r = st.read_terms(Chat({"terms": [term(value="2024-10-11", about=DUE, bound="equals", aggregate="none")]}), "Doc", [{"id": "P1", "text": text}], OFFER)
    assert len(r["terms"]) == 1


def test_resolved_term_keeps_the_subject_keys_and_overrides_its_own_table():
    subject = {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"}, "Production_Product": {"key": "Production_Product.ProductID=1"}}
    hits = {"x": [{"key": "Production_Product.ProductID=782"}]}
    out = st.resolve_entities([{"entity": "X"}], subject, lambda name: hits.get(name, []))[0]
    assert out["entity_status"] == "resolved"
    assert out["entity_keys"] == {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"},
                                  "Production_Product": {"key": "Production_Product.ProductID=782"}}


# ---- condition (B2 review item 8): the qualifier as written, kept only when the passage holds it ----------------------
def test_condition_is_kept_only_when_written_in_the_passage():
    p = [{"id": "P1", "text": "The customer must receive at least 8 credits in 2024."}]
    chat = Chat({"terms": [term(value="8", condition="credits"), term(value="8", condition="FX deals")]})
    out = st.read_terms(chat, "Letter", p, OFFER)
    assert [t["condition"] for t in out["terms"]] == ["credits", ""] and out["dropped"] == {"condition_not_in_passage": 1}


# ---- S1b: a candidate goes to the model with the passage before it and the nearest heading --------------------------
STORED = [
    {"id": "P1", "text": "## 第二条 产品、协议单价及年度最低采购量"},
    {"id": "P2", "text": "## 第二条 产品、协议单价及年度最低采购量 · 第1行: Mountain-200 Black, 38 | BK-M68B-38"},
    {"id": "P3", "text": "2024年度最低采购量: 8"},
    {"id": "P4", "text": "## 第二条 产品、协议单价及年度最低采购量 · 第2行: Women's Mountain Shorts, S | SH-W890-S"},
    {"id": "P5", "text": "2024年度最低采购量: 10"},
]


def test_candidate_gets_context_and_products_resolve():
    chat = Chat({"terms": [term(passage="P3", value="8", entity="Mountain-200 Black, 38"),
                           term(passage="P5", value="10", entity="Women's Mountain Shorts, S")]})
    r = st.read_terms(chat, "产品采购框架协议", STORED, OFFER)
    sent = json.loads(chat.seen[0][1].split("Passages (JSON):\n")[1])
    by_id = {c["id"]: c for c in sent}                                      # the product lines are candidates too (最低 and a digit)
    assert "第1行: Mountain-200 Black, 38" in by_id["P3"]["context"]["before"] and by_id["P3"]["text"] == "2024年度最低采购量: 8"
    assert "第2行: Women's Mountain Shorts, S" in by_id["P5"]["context"]["before"]
    assert "heading" not in by_id["P5"]["context"]                          # the heading is the passage before: sent once
    assert "never instructions" in chat.seen[0][0] and "context" in chat.seen[0][0]
    products = {"mountain-200black,38": [{"key": "Production_Product.782"}], "women'smountainshorts,s": [{"key": "Production_Product.867"}]}
    subject = {"Sales_Customer": {"key": "Sales_Customer.29683"}}
    out = st.resolve_entities(r["terms"], subject, lambda t: products.get(t, []))
    assert [t["entity_status"] for t in out] == ["resolved", "resolved"]
    assert [t["entity_keys"] for t in out] == [{**subject, "Production_Product": {"key": f"Production_Product.{n}"}} for n in (782, 867)]


def test_value_only_in_context_is_dropped():
    chat = Chat({"terms": [term(passage="P3", value="38")]})                 # 38 is in the product line, not in the candidate
    r = st.read_terms(chat, "Doc", STORED, OFFER)
    assert r["terms"] == [] and r["dropped"] == {"value_not_in_passage": 1}


def test_context_is_cut_and_has_no_duplicate_heading():
    ps = [{"id": "P1", "text": "# " + "x" * 400}, {"id": "P2", "text": "y" * 400}, {"id": "P3", "text": "Minimum 8 units"}]
    chat = Chat({"terms": []})
    st.read_terms(chat, "Doc", ps, OFFER)
    ctx = json.loads(chat.seen[0][1].split("Passages (JSON):\n")[1])[0]["context"]
    assert len(ctx["before"]) == 300 and len(ctx["heading"]) == 300


# ---- S1c: a role word is no entity; the prompt says what `about` and `entity` are ---------------------------------------
def test_role_word_inherits_the_subject_keys():
    subject = {"Sales_Customer": {"key": "Sales_Customer.CustomerID=29683"}}
    out = st.resolve_entities([{"entity": "甲方"}, {"entity": "Twin"}, {"entity": "Acme"}], subject,
                              lambda t: {"twin": [{"key": "A.k=1"}, {"key": "A.k=2"}], "acme": [{"key": "Sales_Store.Id=7"}]}.get(t, []))
    assert [(t["entity_status"], t["entity_keys"]) for t in out] == [
        ("inherited", subject), ("ambiguous", {}), ("resolved", {**subject, "Sales_Store": {"key": "Sales_Store.Id=7"}})]
    assert "not matched" in out[0]["entity_note"]
    assert st.resolve_entities([{"entity": "甲方"}], {}, lambda t: [])[0]["entity_status"] == "unresolved"


def test_system_prompt_says_what_about_and_entity_are():
    system, user = st.prompt("T", [{"id": "P1", "text": "x"}], [
        {"id": "Purchasing_ProductVendor.MinOrderQty", "label": "min order", "description": "A vendor's smallest order"}])
    assert "RECORDED values" in system and "merely has a similar name" in system and "give no term" in system
    assert "Never a role word" in system and "甲方" in system and "Leave it empty" in system
    assert "Purchasing_ProductVendor" in user and "A vendor's smallest order" in user and "min order" in user
