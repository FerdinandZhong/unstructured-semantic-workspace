"""Names, synonyms and units with no Latin letter or digit (Chinese) keep their own characters when compared.
The rule is general: text with a Latin letter or digit normalises as before."""
import json

import numpy as np
import pytest

from semantic_pipeline_v2 import concept_catalog as cc
from semantic_pipeline_v2 import concept_induction as ci


def item(label, synonyms=(), evidence=("c1",), unit=None, definition="定义说明文字。"):
    return {"label": label, "definition": definition, "synonyms": list(synonyms), "examples": [], "type": "measure",
            "unit": unit, "grain": None, "evidence": list(evidence)}


def concept(cid, label, **over):
    base = {"id": cid, "label": label, "definition": "说明", "synonyms": [], "examples": [], "type": "attribute",
            "unit": None, "grain": None, "evidence": ["c1"], "origin": "document", "status": "proposed"}
    return {**base, **over}


ORDER = {"c1": 0, "c2": 1, "c3": 2}


def test_norm_keeps_chinese_characters_and_leaves_latin_text_alone():
    assert ci._norm("质保 期") == "质保期" and ci._norm("个月") == "个月" and ci._norm("%") == "%"
    assert ci._norm("Minimum Purchase  Commitments") == "minimum purchase commitment"
    assert ci._norm("保修 Warranty") == "warranty" and ci._norm("") == ""


def test_different_chinese_labels_with_different_synonyms_are_not_merged():
    got = ci._merge_same_names([item("质保期", ["保修期"]), item("违约金", ["罚金"], ["c2"])], ORDER)
    assert [c["label"] for c in got] == ["质保期", "违约金"]


def test_two_concepts_with_the_same_chinese_label_are_merged():
    got = ci._merge_same_names([item("质保期", ["保修期"]), item("质保期", [], ["c2"])], ORDER)
    assert len(got) == 1 and got[0]["evidence"] == ["c1", "c2"]


def test_a_chinese_synonym_shared_with_another_label_merges_them():
    got = ci._merge_same_names([item("质保期", ["保修期"]), item("保修期", [], ["c2"])], ORDER)
    assert len(got) == 1


def test_mixed_chinese_english_names_compare_on_the_latin_part():
    a, b, c = item("质保期 Warranty period"), item("保修 Warranty periods", [], ["c2"]), item("违约金 Penalty", [], ["c3"])
    assert len(ci._merge_same_names([a, b, c], ORDER)) == 2


def check(units, text="质保期为 24 个月，延迟交货违约金为 0.5%，报价有效期 60 日。"):
    reply = json.dumps({"concepts": [item(f"概念{i}", unit=u) for i, u in enumerate(units)]}, ensure_ascii=False)
    return [c["unit"] for c in ci._check_concepts(reply, {"c1": text})]


def test_a_chinese_unit_stated_in_the_evidence_is_kept_and_an_absent_one_is_cleared():
    assert check(["个月", "%", "日", "年", "天"]) == ["个月", "%", "日", None, None]


def test_a_latin_unit_is_checked_as_before():
    assert check(["months", "个月"], "The warranty is 24 months long.") == ["months", None]


def test_canonicalise_does_not_auto_confirm_two_different_chinese_labels():
    a, b = concept("doc:a", "质保期"), concept("doc:b", "违约金", evidence=["c2"])

    class Chat:
        def __init__(self):
            self.n = 0

        def complete(self, system, user):
            self.n += 1
            return json.dumps({"same": []})

    class Emb:
        def embed(self, texts):
            return [np.ones(8).tolist() for _ in texts]   # identical vectors: the pair is always proposed

    chat, fates = Chat(), {}
    out = cc.canonicalise_constrained([a, b], chat, Emb(), ["c1", "c2"], fates=fates)
    assert len(out) == 2 and chat.n == 1 and not fates      # asked the model, not merged without one
    out = cc.canonicalise_constrained([a, concept("doc:c", "质保期", evidence=["c2"])], Chat(), Emb(), ["c1", "c2"],
                                      fates=fates)
    assert len(out) == 1 and fates["doc:c"]["into"] == "doc:a"   # the same label is one concept, no model call


def test_the_vote_matches_identical_chinese_labels_and_not_different_ones():
    full = [concept("doc:a", "质保期", definition="")]
    same = [concept("x", "质保期", definition="")]
    other = [concept("y", "违约金", definition="")]
    assert cc.found_in_run(full[0], same, {"c1"}) and not cc.found_in_run(full[0], other, {"c1"})


CHUNKS = [{"chunk_id": f"k{i}", "title": "合同", "text": t} for i, t in enumerate([
    "质保期为 24 个月，自验收之日起算。", "延迟交货违约金为 0.5%，每日计算。", "报价有效期 60 日。",
    "买方为示例电池系统有限公司。"], 1)]


class Fake:
    """Induction reply with Chinese labels, each also carrying its own Chinese synonym."""
    def complete(self, system, user):
        p = json.loads(user)
        assert p["task"] == "induce"
        spec = [("质保期", "个月", "24 个月"), ("延迟交货违约金", "%", "0.5%"), ("报价有效期", "日", "60 日"), ("买方", None, "示例")]
        out = []
        for (label, unit, _), c in zip(spec, p["chunks"]):
            out.append({"label": label, "definition": f"{label}的说明。", "synonyms": [label + "条款"], "examples": [],
                        "type": "measure", "unit": unit, "grain": None, "evidence": [c["id"]]})
        return json.dumps({"concepts": out}, ensure_ascii=False)


def test_chinese_synonym_concepts_stay_distinct_and_keep_their_units_end_to_end():
    got = ci.induce(CHUNKS, Fake(), merge=False)
    assert [c["label"] for c in got] == ["质保期", "延迟交货违约金", "报价有效期", "买方"]
    assert [c["unit"] for c in got] == ["个月", "%", "日", None]
    assert [c["evidence"] for c in got] == [["k1"], ["k2"], ["k3"], ["k4"]]
