"""Chinese contract linking (plan docs/plans/2026-11-25-v2-zh-contract-linking.md). Written before the code.

Switches, both off by default: V2_ZH_SOURCES registers the six Chinese contracts; V2_ZH_LINKING turns on the general
Chinese-document fixes (table cells as passages, label：value lines as passages, Chinese date and number forms in the
value check, an English gloss of Chinese business words at retrieval, Chinese entity words before an identifier).
Values here are made up or come from the English demo; none comes from the answer key.
"""
import json

import pytest

from semantic_pipeline_v2 import workspace, zh_text
from semantic_pipeline_v2.chunk_index import units_from_pages
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.interpreter import apply_guards
from semantic_pipeline_v2.originals import checked_original, load_originals
from semantic_pipeline_v2.path1 import Path1Mapper

ON = {"V2_ZH_LINKING": "1"}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("V2_ZH_LINKING", "1")


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv("V2_ZH_LINKING", raising=False)


# ---------------------------------------------------------------- registry (V2_ZH_SOURCES)

def zh_ids(dataset="manufacturing"):
    return [s["id"] for s in workspace.load_workspace(dataset)["sources"] if ":MFG-ZH-" in s["id"]]


def test_registry_off_by_default(monkeypatch):
    monkeypatch.delenv("V2_ZH_SOURCES", raising=False)
    assert zh_ids() == []
    assert not [k for k in load_originals() if ":MFG-ZH-" in k]


def test_registry_on_adds_six_labelled_sources(monkeypatch):
    monkeypatch.setenv("V2_ZH_SOURCES", "1")
    rows = [s for s in workspace.load_workspace("manufacturing")["sources"] if ":MFG-ZH-" in s["id"]]
    assert len(rows) == 6
    for row in rows:
        assert row["label"] == "Synthetic" and row["kind"] == "synthetic-document" and row["attribution"]
    originals = load_originals()
    for row in rows:
        original = originals[row["id"]]
        assert original.digest == row["citation"]["sha256"] and original.content_type[0] == "application/pdf"
        with checked_original(original) as (status, _, _):
            assert status == "available"
    assert zh_ids("financial-services") == []


# ---------------------------------------------------------------- text normalisation and gloss

@pytest.mark.parametrize("raw,want", [
    ("2023年3月7日", "2023-03-07"), ("２０２３年１２月１日前", "2023-12-01前"), ("1,234.50", "1234.50"),
    ("单价：12.5", "单价:12.5"), ("0.3‰", "0.3‰")])
def test_normalise(raw, want):
    assert zh_text.normalise(raw) == want


def test_gloss_names_business_words_only_for_cjk():
    words = zh_text.gloss("数量: 7\n交货期限: 2023年3月7日")
    assert "quantity" in words and "due date" in words
    assert zh_text.gloss("Quantity: 7") == ""


# ---------------------------------------------------------------- units

TABLE = ("## 一、货物\n\n| 序号 | 名称 | 规格型号 | 数量 | 单价 | 备注 |\n| --- | --- | --- | --- | --- | --- |\n"
         "| 1 | Widget A | WA-1 | 7 | 12.5 | x |\n| 2 | Widget B | WB-2 | 3 | 4.25 | x |\n")
FIELDS = "合同编号：AB-1\n\n签订日期：2023年3月7日\n\n☑交货地点：买方仓库。\n\n本合同一式两份，双方各执一份。\n"
ENGLISH = "| Item | Name | Qty |\n| --- | --- | --- |\n| 1 | Widget A | 7 |\n| 2 | Widget B | 3 |\n"


def page(markdown):
    return [{"index": 0, "markdown": markdown}]


def test_units_off_keep_table_whole(off):
    units = units_from_pages(page(TABLE))
    assert [u["element"] for u in units] == ["text", "table"]


def test_units_on_split_cjk_table_into_cells(on):
    units = units_from_pages(page(TABLE))
    texts = [u["text"] for u in units]
    assert "数量: 7" in texts and "单价: 4.25" in texts and "规格型号: WB-2" in texts
    assert not any(t.startswith(("序号", "备注")) for t in texts)        # row number and blank cells give no passage
    assert all(u["element"] == "field" for u in units if ":" in u["text"] and not u["text"].startswith("#"))
    heads = [t for t in texts if t.startswith("## ") and "行:" in t]
    assert len(heads) == 2 and "第1行" in heads[0] and "Widget A" in heads[0]   # each row has its own heading


def test_units_on_leave_english_table_whole(on):
    assert [u["element"] for u in units_from_pages(page(ENGLISH))] == ["table"]


def test_units_on_split_cjk_label_value_lines(on):
    units = units_from_pages(page(FIELDS))
    fields = [u["text"] for u in units if u["element"] == "field"]
    assert fields == ["合同编号: AB-1", "签订日期: 2023年3月7日", "交货地点: 买方仓库。"]
    assert any(u["element"] == "text" and "一式两份" in u["text"] for u in units)


def test_units_off_keep_label_value_lines(off):
    assert all(u["element"] == "text" for u in units_from_pages(page(FIELDS)))


# ---------------------------------------------------------------- value check

def link(value, unit=None):
    return {"definition_id": "d", "relation": "states_value_of", "stated_value": value, "unit": unit, "period": None,
            "entity": None, "reason": "r"}


CARD = {"unit": None}


def test_guard_off_drops_iso_date_of_a_chinese_date(off):
    assert apply_guards(link("2023-03-07"), "交货期限: 2023年3月7日", CARD)["stated_value"] is None


def test_guard_on_keeps_iso_date_and_chinese_numbers(on):
    assert apply_guards(link("2023-03-07"), "交货期限: 2023年3月7日", CARD)["stated_value"] == "2023-03-07"
    assert apply_guards(link("2023年3月7日"), "交货期限：2023年3月7日前", CARD)["stated_value"] == "2023年3月7日"
    assert apply_guards(link("1234.5"), "金额：1,234.5", CARD)["stated_value"] == "1234.5"
    assert apply_guards(link("9.9"), "金额：1,234.5", CARD)["stated_value"] is None


# ---------------------------------------------------------------- retrieval gloss

class Recorder:
    space = None

    def __init__(self):
        self.seen = []

    def embed(self, texts):
        self.seen += list(texts)
        return [[1.0, 0.0]] * len(texts)


@pytest.mark.parametrize("enabled", [False, True])
def test_retrieval_query_gets_gloss_only_when_on(monkeypatch, enabled):
    if enabled:
        monkeypatch.setenv("V2_ZH_LINKING", "1")
    else:
        monkeypatch.delenv("V2_ZH_LINKING", raising=False)
    recorder = Recorder()
    mapper = Path1Mapper(workspace.load_workspace("manufacturing"), recorder)
    mapper.map_many([{"text": "数量: 7", "context": "Document: 合同"}])
    query = recorder.seen[-1]
    assert ("quantity" in query) is enabled


# ---------------------------------------------------------------- entity words before an identifier

@pytest.fixture(scope="module")
def keys():
    return EntityKeys(workspace.load_workspace("manufacturing"))


def stated(keys, text):
    return {f"{t}.{c}={v}" for t, c, v in keys.stated(text)}


def test_chinese_entity_words_off(off, keys):
    assert stated(keys, "订单 51131，供应商 1518") == set()


def test_chinese_entity_words_on(on, keys):
    found = stated(keys, "销售订单号：51131；供应商编号 1518")
    assert "Sales_SalesOrderHeader.SalesOrderID=51131" in found
    assert "Purchasing_Vendor.BusinessEntityID=1518" in found
    assert stated(keys, "数量 51131") == set()          # a number after a word that names no entity stays unresolved


# ---------------------------------------------------------------- round 2

def test_row_heading_names_the_section(on):
    heads = [u["text"] for u in units_from_pages(page(TABLE)) if u["text"].startswith("## ") and "行:" in u["text"]]
    assert len(heads) == 2 and all("一、货物" in h for h in heads)


def card_of(table, column):
    from semantic_pipeline_v2.definition_cards import load_cards
    cards = load_cards(workspace.load_workspace("manufacturing"))
    return cards[f"manufacturing:definition:adventureworks_manufacturing_demo/field/{table}/{column}"]


def held(keys, table, column, value, passage):
    from semantic_pipeline_v2.evidence_links import _zh_value_not_held
    return not _zh_value_not_held({"stated_value": value}, card_of(table, column), keys, passage)


def test_text_value_must_be_held_by_its_column_on(on, keys):
    name = sorted(keys.values("Production_Product", "Name"))[0]
    assert held(keys, "Production_Product", "Name", name, f"名称: {name}")
    assert not held(keys, "Production_UnitMeasure", "Name", "台", "计量单位: 台")
    assert held(keys, "Production_UnitMeasure", "Name", "Crate", "unit: Crate")   # Chinese passages only
    assert held(keys, "Sales_SalesOrderDetail", "OrderQty", "999999", "数量: 999999")   # numbers may differ from the table


def test_text_value_check_off(off, keys):
    assert held(keys, "Production_UnitMeasure", "Name", "台", "计量单位: 台")
