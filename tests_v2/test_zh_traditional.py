"""Traditional Chinese forms in the Chinese helpers (plan docs/plans/2026-12-01-v2-traditional-chinese-recording.md,
TC-1 to TC-3). Written before the code. Values are made up."""
import re

import pytest

from semantic_pipeline_v2 import ui_lang, zh_text

TWINS = {"數量": "数量", "單價": "单价", "總額": "总额", "採購訂單": "采购订单", "買方": "买方", "賣方": "卖方",
         "供應商": "供应商", "交貨": "交货", "產品": "产品", "編號": "编号"}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("V2_ZH_LINKING", "1")
    monkeypatch.delenv("V2_ZH_PARTS", raising=False)


@pytest.mark.parametrize("traditional,simplified", TWINS.items())
def test_tc1_traditional_word_gets_the_simplified_gloss(on, traditional, simplified):
    assert zh_text.gloss(simplified)
    assert zh_text.gloss(traditional) == zh_text.gloss(simplified)


def test_tc1_traditional_passage_gets_the_simplified_gloss(on):
    simplified = "采购订单编号：7\n买方：甲\n卖方：乙\n产品数量：3，单价：12.5，总额：37.5\n交货期限：2023年3月7日"
    traditional = "採購訂單編號：7\n買方：甲\n賣方：乙\n產品數量：3，單價：12.5，總額：37.5\n交貨期限：2023年3月7日"
    assert zh_text.gloss(traditional) == zh_text.gloss(simplified)
    assert zh_text.with_gloss(traditional).split("\n")[-1] == zh_text.with_gloss(simplified).split("\n")[-1]


def test_tc1_every_simplified_key_has_a_complete_traditional_twin():
    for key, sense in zh_text.GLOSSARY.items():
        twin = zh_text.traditional(key)
        assert len(twin) == len(key) and zh_text.TRADITIONAL_GLOSSARY[twin] == sense   # no key lost, same sense
        twin.encode("big5")                         # every character has a Traditional form (Big5 has no 订, 单, 号)
        assert (twin == key) == (not set(key) & set(zh_text.TO_TRADITIONAL))
    assert all(zh_text.traditional(c) != c for c in zh_text.TO_TRADITIONAL)
    for alts in zh_text.ENTITY_WORDS.values():                 # each Simplified entity word has its twin beside it
        words = alts.split("|")
        assert all(zh_text.traditional(w) in words for w in words)


def test_tc1_taiwan_words_are_glossed(on):
    assert "purchase order" in zh_text.gloss("採購單")
    assert "vendor" in zh_text.gloss("廠商")
    assert "warranty" in zh_text.gloss("保固期間")


@pytest.mark.parametrize("entity,text,ident", [
    ("PurchaseOrder", "採購訂單編號：4012", "4012"), ("PurchaseOrder", "採購單號 4012", "4012"),
    ("Vendor", "供應商編號：1518", "1518"), ("Vendor", "廠商代碼 1518", "1518"), ("Product", "產品號碼 #707", "707"),
    ("Order", "訂單 51131", "51131"), ("Vendor", "供应商编号：1518", "1518")])
def test_tc1_traditional_entity_words_label_an_identifier(entity, text, ident):
    pattern = re.compile("(?:" + zh_text.ENTITY_WORDS[entity] + ")" + zh_text.ID_TAIL)
    assert pattern.search(text)[1] == ident


@pytest.mark.parametrize("text", ["約 1.2萬 小時", "共 3億 元", "兩萬", "約一萬二千小時", "1.2万", "两亿"])
def test_tc2_magnitude_words_are_caught_in_both_scripts(text):
    assert ui_lang.magnitude(text)


def test_tc2_plain_figures_are_not_magnitudes():
    assert not ui_lang.magnitude("共 12,000 小時") and not ui_lang.magnitude("萬一")


def test_tc3_without_the_switch_traditional_text_gets_no_gloss(monkeypatch):
    monkeypatch.delenv("V2_ZH_LINKING", raising=False)
    assert zh_text.gloss("數量 單價 採購單 廠商") == ""
    assert "quantity" in zh_text.gloss("数量")           # the Simplified glossary is what it was


# ---------------------------------------------------------------- fix round (review, 1 December 2026)

@pytest.mark.parametrize("traditional,simplified", [("交貨週期", "交货周期"), ("生產週期", "生产周期")])
def test_fix_week_forms_get_the_simplified_gloss(on, traditional, simplified):
    assert zh_text.gloss(traditional) == zh_text.gloss(simplified) and zh_text.gloss(simplified) != "delivery due date"


@pytest.mark.parametrize("word", ["品質保證期", "保固期", "保固期間", "質量保證期"])
def test_fix_taiwan_warranty_words_gloss_as_warranty_period(on, word):
    assert zh_text.gloss(word) == zh_text.gloss("质量保证期") == "warranty period"


def test_fix_passage_gloss_is_not_empty(on):
    assert zh_text.gloss("採購訂單編號：7") and zh_text.gloss("采购订单编号：7")
