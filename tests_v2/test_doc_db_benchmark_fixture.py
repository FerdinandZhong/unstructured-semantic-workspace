"""Checks the shape and the arithmetic of the document-plus-database benchmark fixture (synthetic)."""
import json
from decimal import Decimal
from pathlib import Path

DATA = json.loads((Path(__file__).parent / "fixtures" / "doc_db_summary" / "benchmark.json").read_text("utf-8"))
QUESTIONS = {q["id"]: q for q in DATA["questions"]}
ROW_KEYS = {"document", "clause", "about", "entity", "entity_name", "period", "stated", "unit", "test",
            "recorded", "result", "gap", "amended_from", "source"}


def test_ten_questions():
    assert list(QUESTIONS) == [f"DS-B{n}" for n in range(1, 11)]


def test_rows_have_keys():
    for q in QUESTIONS.values():
        assert q["expect"] in ("answered", "refused")
        if q["expect"] == "answered":
            assert q["rows"], q["id"]
        for r in q["rows"]:
            assert ROW_KEYS <= set(r), (q["id"], ROW_KEYS - set(r))


def test_gap_is_difference():
    for q in QUESTIONS.values():
        for r in q["rows"]:
            if r["test"] in ("meets", "within"):
                gap = abs(Decimal(r["stated"]) - Decimal(r["recorded"]))
                assert gap == Decimal(r["gap"]).quantize(Decimal("0.001")), (q["id"], r["document"], r["clause"])


def test_ratio_rounds_to_2_20_percent():
    (row,) = QUESTIONS["DS-B2"]["rows"]
    assert row["parts"] == {"numerator": "411", "denominator": "18700", "numerator_about": "RejectedQty",
                            "denominator_about": "ReceivedQty"}
    assert (Decimal(411) / Decimal(18700) * 100).quantize(Decimal("0.01")) == Decimal(row["recorded"]) == Decimal("2.20")
    assert Decimal(row["recorded"]) - Decimal(row["stated"]) == Decimal(row["gap"])


def test_refusal_has_no_rows():
    assert QUESTIONS["DS-B10"]["expect"] == "refused" and QUESTIONS["DS-B10"]["rows"] == []
