"""Round 3e (OF-41): a form header printed as a table of label, value, label, value (labels bold) gives one field
per pair, not a header row and data rows."""
import pytest

from semantic_pipeline_v2.chunk_index import _zh_units

HEADER = """|  **Purchase order no.** | 81 | **Vendor** | Advanced Bicycles  |
| --- | --- | --- | --- |
|  **Vendor account** | ADVANCED0001 | **Order date** | 2023-02-08  |
|  **Ship date** | 2023-02-17 | **Buyer** |   |"""

LINES = """|  Line | Item | Product number | Quantity  |
| --- | --- | --- | --- |
|  1 | Hex Nut 1 | HJ-1420 | 3  |
|  2 | Hex Nut 2 | HJ-1428 | 3  |"""


def test_bold_label_value_pairs_give_one_field_each():
    units = _zh_units(HEADER, True, forms=True)
    assert [u["text"] for u in units] == ["Purchase order no.: 81", "Vendor: Advanced Bicycles",
                                          "Vendor account: ADVANCED0001", "Order date: 2023-02-08",
                                          "Ship date: 2023-02-17"]
    assert all(u["element"] == "field" for u in units)


def test_one_row_of_pairs_is_cut_too():
    units = _zh_units("| **Subtotal** | 560.01 | **Tax** | 44.80 |\n| --- | --- | --- | --- |", True, forms=True)
    assert [u["text"] for u in units] == ["Subtotal: 560.01", "Tax: 44.80"]


def test_line_table_is_unchanged():
    texts = [u["text"] for u in _zh_units(LINES, True, forms=True)]
    assert "Product number: HJ-1420" in texts and texts[0].startswith("## Row 1")


def test_off_without_form_fields():
    assert _zh_units(HEADER, True, forms=False) is None


# Header pairs without bold labels (OCR returns either form of the same header): recognised by shape, not by words.
BOLD = """| **Purchase order no.** | 81 | **Vendor** | Advanced Bicycles |
| --- | --- | --- | --- |
| **Vendor account** | ADVANCED0001 | **Order date** | 2023-02-08 |
| **Ship date** | 2023-02-17 | **Buyer** | Eastfield Cycle Supply Ltd. (fictional) |
| **Buyer reference** | BR-5287 | **Contact** | buyers@northgate-cycle.example |"""
PLAIN = BOLD.replace("**", "")
EIGHT = ["Purchase order no.: 81", "Vendor: Advanced Bicycles", "Vendor account: ADVANCED0001",
         "Order date: 2023-02-08", "Ship date: 2023-02-17", "Buyer: Eastfield Cycle Supply Ltd. (fictional)",
         "Buyer reference: BR-5287", "Contact: buyers@northgate-cycle.example"]


def _fields(text):
    return [u["text"] for u in _zh_units(text, True, forms=True) or []]


def test_plain_header_pairs_give_the_same_eight_fields_as_bold():
    assert _fields(BOLD) == EIGHT
    units = _zh_units(PLAIN, True, forms=True)
    assert [u["text"] for u in units] == EIGHT
    assert all(u["element"] == "field" and not u.get("cell") for u in units)


def test_plain_header_is_cut_as_fields_not_table_cells_end_to_end(monkeypatch):
    from multimedia_rag import chunking
    from semantic_pipeline_v2 import chunk_index
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    units = chunk_index.units_from_pages([{"index": 0, "markdown": "# Purchase order\n\n" + PLAIN + "\n"}])
    chunks = chunk_index.chunk_units(units, chunking.ChunkConfig(), document_id="d", name="n", kind="pdf")
    assert [c["text"] for c in chunks if c["element_kind"] == "field"] == EIGHT
    assert {c["strategy"] for c in chunks if c["element_kind"] == "field"} == {"whole_field"}


def test_plain_chinese_header_pairs_are_cut_as_pairs():
    text = """| 合同编号 | SC-ZH-2024-057159 | 签订日期 | 2024年9月29日 |
| --- | --- | --- | --- |
| 买受人 | Efficient Cycling（样例客户） | 出卖人 | 示例自行车制造有限公司 |
| 签订地点 | 示例市 | 交货期限 | 2024年10月11日 |"""
    assert _fields(text) == ["合同编号: SC-ZH-2024-057159", "签订日期: 2024年9月29日",
                             "买受人: Efficient Cycling（样例客户）", "出卖人: 示例自行车制造有限公司",
                             "签订地点: 示例市", "交货期限: 2024年10月11日"]


def test_plain_header_pair_with_a_blank_value_skips_it():
    text = PLAIN.replace("Eastfield Cycle Supply Ltd. (fictional)", " ")
    assert _fields(text) == [t for t in EIGHT if not t.startswith("Buyer:")]


def _is_table(text):
    units = _zh_units(text, True, forms=True)
    return units and units[0]["text"].startswith(("## Row 1", "## 第1行")) and any(u.get("cell") for u in units)


def test_real_tables_with_even_columns_stay_tables():
    item = "| Item | Qty | Unit | Price |\n| --- | --- | --- | --- |\n| Hex nut | 3 | pcs | 4.50 |\n| Bolt | 10 | pcs | 1.20 |"
    years = ("| Region | 2024 | 2025 | Growth |\n| --- | --- | --- | --- |\n| North | 120 | 135 | 12% |\n"
             "| South | 90 | 99 | 10% |")
    two_rows = "| Name | Role | Team | City |\n| --- | --- | --- | --- |\n| Ann Lee | Lead | Core | Oslo |"
    repeated = ("| Part | Colour | Finish | Supplier |\n| --- | --- | --- | --- |\n| Frame | Red | Matte | Contoso |\n"
                "| Fork | Red | Matte | Contoso |")
    quarters = "| Name | Q1 | Region | Q2 |\n| --- | --- | --- | --- |\n| Alice | 10 | North | 12 |\n| Bob | 7 | South | 9 |"
    for text in (item, years, two_rows, repeated, quarters):
        assert _is_table(text), text


def test_odd_column_block_is_unaffected():
    text = "| Purchase order no. | 81 | Vendor |\n| --- | --- | --- |\n| Vendor account | ADVANCED0001 | Order date |"
    assert _fields(text) == ["## Row 1: Vendor account | ADVANCED0001", "Purchase order no.: Vendor account",
                             "81: ADVANCED0001", "Vendor: Order date"]


def test_an_empty_trailing_pair_slot_does_not_stop_the_cut():
    text = """| 任务编号 | 62964 | 加工产品 | HL Touring Handlebars | 产品型号 | HB-T928 |
| --- | --- | --- | --- | --- | --- |
| 计划数量 | 399 | 完工入库 | 399 | 报废件数 | 0 |
| 下达日期 | 2025年3月3日 | 结束日期 | 2025年3月19日 | 要求完成日 | 2025年3月14日 |
| 班组长 | 郑海波（虚构） | 指导文件号 | ZD-2859 |  |  |"""
    assert _fields(text) == ["任务编号: 62964", "加工产品: HL Touring Handlebars", "产品型号: HB-T928", "计划数量: 399",
                             "完工入库: 399", "报废件数: 0", "下达日期: 2025年3月3日", "结束日期: 2025年3月19日",
                             "要求完成日: 2025年3月14日", "班组长: 郑海波（虚构）", "指导文件号: ZD-2859"]
    total = "| Item | Qty | Unit | Price |\n| --- | --- | --- | --- |\n| Bolt 10 mm | 3 | pcs | 4.50 |\n| Total |  |  | 4.50 |"
    assert _is_table(total)


def _table(*rows):
    width = rows[0].count("|") - 1
    return "\n".join([rows[0], "|" + " --- |" * width, *rows[1:]])


# Review fixes: real tables whose heading row holds a year or a period and whose values carry a unit stay tables.
REVIEW_TABLES = {
    "a_quarter_headings": _table("| Metric | Q1 2025 | Segment | Q2 2025 |", "| Revenue | 1.2m | Retail | 1.4m |",
                                 "| Margin | 12% | Online | 14% |"),
    "b_year_amount_headings": _table("| 收入项目 | 2024年金额 | 支出项目 | 2024年金额 |", "| 销售收入 | 120万 | 采购成本 | 80万 |",
                                     "| 服务收入 | 30万 | 人工成本 | 25万 |"),
    "c_year_headings": _table("| 类别 | 2024年 | 说明 | 2025年 |", "| 收入 | 增长 | 支出 | 下降 |"),
    "d_dated_headings": _table("| Phase | Start 2025-01-01 | Owner | End 2025-03-31 |", "| Design | Jan | Ann | Feb |",
                               "| Build | Mar | Ben | Apr |"),
    "e_bilingual_headings": _table("| Item 项目 | Value 2024 | Note 备注 | Value 2025 |",
                                   "| Sales 销售 | 1,200 元 | Cost 成本 | 800 元 |"),
}


@pytest.mark.parametrize("name", sorted(REVIEW_TABLES))
def test_review_tables_with_period_headings_stay_tables(name):
    assert _is_table(REVIEW_TABLES[name])


# One negative per cue. Each has a first-row value with a digit, no space and no shared shape, so only the named cue
# stops it (checked by removing each cue in turn).
CUE_TABLES = {
    "distinct_labels": _table("| Model | AX-100 | Model | B7 |", "| Colour | Red | Colour | Blue |",
                              "| Weight | 12 kg | Weight | 9 kg |"),                     # a two-up product comparison
    "digit_free_labels": _table("| Product | FY24 | Units sold | Notes |", "| Bikes | 1.2m | 340 | Strong demand |",
                                "| Parts | n/a | 120 | Flat |"),                          # counts in a label column
    "short_labels": _table("| Control | AC-01 | Description | Owner |",
                           "| Access review | Quarterly | Managers review every user account each quarter | Ann |"),
    "filled_labels": _table("| Contract | C-2024-7 | Party | Acme Ltd |", "|  | Amendment A | Guarantor | Beta Ltd |"),
    "rows_at_most_six": _table(*[f"| Team {a} | {n} | Team {b} | {m} |".replace("Team ", "")
                                 for a, n, b, m in [("Lions", 3, "Bears", 1), ("Hawks", 2, "Wolves", 2),
                                                    ("Sharks", 0, "Eagles", 4), ("Tigers", 1, "Owls", 1),
                                                    ("Foxes", 5, "Bulls", 2), ("Rams", 2, "Cobras", 3),
                                                    ("Pumas", 1, "Jets", 0)]]),   # seven rows of match results
    "value_in_first_row": _table("| Name | Role | Team | City |", "| Ann Lee | Lead | Core | Oslo 2 |"),
    "not_a_lone_year": _table("| 项目 | 2024年 | 负责人 | 备注 |", "| 收入 | 增长 | 张三 | 稳定 |",
                              "| 支出 | 下降 | 李四 | 可控 |"),               # one year column, so no shared shape
    "no_shared_heading_shape": _table("| Metric | Q1 | Segment | Q2 |", "| Revenue | Up | Retail | Flat |",
                                      "| Margin | Down | Online | Up |"),
    "no_quantity_column": _table("| Student | Test1 | Class | Final |", "| Ann | 78 pts | Red | 81 pts |",
                                 "| Bob | 64 pts | Blue | 70 pts |"),   # scores with a unit
}


@pytest.mark.parametrize("name", sorted(CUE_TABLES))
def test_each_cue_alone_keeps_a_real_table(name):
    assert _is_table(CUE_TABLES[name])


def test_a_trailing_colon_is_not_doubled():
    text = _table("| Order no.: | 81 | Vendor： | Acme |", "| Account: | AC01 | Date: | 2023-02-08 |")
    assert _fields(text) == ["Order no.: 81", "Vendor: Acme", "Account: AC01", "Date: 2023-02-08"]
