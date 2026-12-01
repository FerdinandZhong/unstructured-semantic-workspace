"""Round 3g (OF-44): with V2_TURN_PASSAGES a transcript is cut at speaker turns, a question stays with its answer."""
import json
from pathlib import Path

from multimedia_rag.chunking import ChunkConfig
from semantic_pipeline_v2.chunk_index import chunk_units, units_from_pages

ROOT = Path(__file__).resolve().parents[1]


def turn(speaker, text, start):
    return {"text": text, "element": "transcript", "speaker": speaker, "startSeconds": start, "endSeconds": start + 1}


FILLER = "We reviewed the delivery schedule for the next quarter and the warehouse capacity in detail. "
QUESTION = ("Before we close the case, could you confirm the exact amount of the disputed card charge and the currency "
            "it was billed in?")
ANSWER = ("Yes, the statement shows $879.90 in Sing dollars, charged on the third of November by the online merchant "
          "I mentioned.")


def call():
    """Agent turns of filler, then a question whose answer today falls in the next passage."""
    units, t = [], 0
    for n in range(6):
        units.append(turn("agent" if n % 2 == 0 else "customer", FILLER + f"Point {n}.", t))
        t += 2
    units.append(turn("agent", QUESTION, t))
    units.append(turn("customer", ANSWER, t + 2))
    for n in range(4):
        units.append(turn("agent" if n % 2 == 0 else "customer", FILLER + f"Later {n}.", t + 4 + 2 * n))
    return units


def cut(units, monkeypatch, on, size=800):
    if on:
        monkeypatch.setenv("V2_TURN_PASSAGES", "1")
    else:
        monkeypatch.delenv("V2_TURN_PASSAGES", raising=False)
    return chunk_units(units, ChunkConfig(size=size), document_id="d", name="n", kind="audio")


def together(chunks, *texts):
    return any(all(x in c["text"] for x in texts) for c in chunks)


def test_off_by_default_keeps_the_cut_by_length(monkeypatch):
    units = call()
    off = cut(units, monkeypatch, False)
    monkeypatch.setenv("V2_TURN_PASSAGES", "0")
    assert chunk_units(units, ChunkConfig(), document_id="d", name="n", kind="audio") == off
    assert not together(off, QUESTION, ANSWER)   # the defect: the answer sits in the next passage


def test_question_and_answer_share_a_passage(monkeypatch):
    chunks = cut(call(), monkeypatch, True)
    assert together(chunks, QUESTION, ANSWER)


def test_passages_start_and_end_at_turns(monkeypatch):
    units = call()
    whole = {u["text"] for u in units}
    for chunk in cut(units, monkeypatch, True):
        assert all(part in whole for part in chunk["text"].split("\n\n")), chunk["text"]
        assert len(chunk["text"]) <= 800


def test_short_exchanges_share_a_passage(monkeypatch):
    units = [turn("a", "Hello.", 0), turn("b", "Hi.", 1), turn("a", "Ready?", 2), turn("b", "Yes.", 3)]
    chunks = cut(units, monkeypatch, True)
    assert len(chunks) == 1 and chunks[0]["speaker"] == "a, b"


def test_speakers_and_seconds_follow_the_passage(monkeypatch):
    units = call()
    for chunk in cut(units, monkeypatch, True):
        inside = [u for u in units if u["text"] in chunk["text"]]
        assert chunk["start_seconds"] == min(u["startSeconds"] for u in inside)
        assert chunk["end_seconds"] == max(u["endSeconds"] for u in inside)
        assert set(chunk["speaker"].split(", ")) == {u["speaker"] for u in inside}


def test_a_long_turn_is_still_split(monkeypatch):
    units = [turn("a", FILLER * 30, 0), turn("b", "Fine.", 60)]
    chunks = cut(units, monkeypatch, True)
    alone = cut(units[:1], monkeypatch, False)   # today's split of the long turn by length
    assert len(alone) > 1 and chunks[:-1] == alone and chunks[-1]["text"] == "Fine."


def test_no_speakers_falls_back(monkeypatch):
    units = [{**u, "speaker": None} for u in call()]
    assert cut(units, monkeypatch, True) == cut(units, monkeypatch, False)


def test_other_sources_are_unchanged(monkeypatch):
    pages = [{"index": 1, "markdown": "# Terms\n\n" + FILLER * 20 + "\n\n| a | b |\n| - | - |\n| 1 | 2 |"},
             {"index": 2, "markdown": "Vendor   Acme\nInvoice no.   42\nDate   2026-01-01\n\n" + FILLER * 12}]
    units = units_from_pages(pages)
    assert cut(units, monkeypatch, True) == cut(units, monkeypatch, False)


def test_demo_call_keeps_its_cut(monkeypatch):
    """The Jade call (791 characters) is one passage either way."""
    data = json.loads((ROOT / "demo_data/finance/jade_transcript.json").read_text())
    units = [{"text": data["text"][s["start"]:s["end"]], "element": "transcript", "speaker": s["speaker"],
              "startSeconds": s["startSeconds"], "endSeconds": s["endSeconds"]} for s in data["spans"]]
    assert cut(units, monkeypatch, True) == cut(units, monkeypatch, False)


def _paired(monkeypatch, question):
    units = call()
    units[6] = {**units[6], "text": question}
    return together(cut(units, monkeypatch, True), question, ANSWER)


def test_full_width_question_mark_pairs(monkeypatch):
    assert _paired(monkeypatch, QUESTION[:-1] + "？")


def test_question_mark_before_a_closing_quote_pairs(monkeypatch):
    assert _paired(monkeypatch, QUESTION + '"') and _paired(monkeypatch, "「" + QUESTION[:-1] + "？」")


def test_one_unit_without_a_speaker_falls_back(monkeypatch):
    units = call()
    units[3] = {**units[3], "speaker": None}
    assert cut(units, monkeypatch, True) == cut(units, monkeypatch, False)
