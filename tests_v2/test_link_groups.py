"""Stated records, roles and call segments (plan docs/plans/2026-11-24-v2-link-groups-roles.md, P1 to P5).

`V2_LINK_GROUPS=1`: the decision returns a group and a role per link; code groups the links into stated records and
checks them. `V2_CALL_SEGMENTS=1`: one call per recording labels its turns; chunks are cut at segment changes.
Both are off by default; with both off every prompt is byte-identical to the prompts before this change (T0).
Model replies come from a scripted client (a test double). The call and the documents are synthetic, written for
this test. Identifiers are made up.
"""
from hashlib import sha256
import json
from urllib.parse import urlencode

import pytest

from multimedia_rag.chunking import ChunkConfig
from semantic_pipeline_v2 import interpreter as interp
from semantic_pipeline_v2.chunk_index import chunk_units, units_from_observations
from semantic_pipeline_v2.definition_cards import load_cards
from semantic_pipeline_v2.evidence_links import EntityKeys, EvidenceLinks, build_links
from semantic_pipeline_v2.interpreter import Interpreter, InterpreterError, validate_reply
from semantic_pipeline_v2.workspace import load_workspace, review_database

F = "financial-services:definition:finance_workbook_demo/field/"
AMOUNT, CUSTOMER, TXDATE = F + "CreditCard_Txn/Amount", F + "CreditCard_Txn/CustomerID", F + "CreditCard_Txn/TransactionDate"
M = "manufacturing:definition:adventureworks_manufacturing_demo/field/"
DUE = M + "Sales_SalesOrderHeader/DueDate"
CALL = "financial-services:source:call-synthetic-1"
TXN, CUSTOMERS = "CreditCard_Txn", "Customers"

# A synthetic card-services call: identity check with the last own purchase, then the disputed charge.
TURNS = [
    ("agent", "Thank you for calling Card Services. Before we start I need to verify your identity."),
    ("caller", "Sure. My customer ID is CUS10001."),
    ("agent", "Thank you. Can you tell me the amount of your last purchase on the card?"),
    ("caller", "My last purchase was 46.80 USD at a bookshop."),
    ("agent", "You are verified. How can I help you today?"),
    ("caller", "There is a charge of 879.90 USD on my statement that I did not make."),
    ("agent", "I can see the 879.90 USD transaction. I will look at where it was made."),
    ("agent", "I will open a dispute and send you a new card within five working days."),
    ("caller", "Thank you, that is all."),
    ("agent", "Thank you for calling. Goodbye."),
]
SEGMENTS = [("identity_verification", 0), ("problem_statement", 5), ("investigation", 6),
            ("resolution_and_promises", 7), ("closing", 8)]


def observations():
    return [{"quote": text, "citation": {"speaker": who, "startSeconds": float(4 * n), "endSeconds": float(4 * n + 3)}}
            for n, (who, text) in enumerate(TURNS)]


def as_rows(chunks, source=CALL):
    return [{"chunk_id": c["id"], "source_id": source, "source_revision": "a" * 64, "start_offset": c["start"],
             "end_offset": c["end"], "page": c["page"], "text": c["text"], "speaker": c["speaker"],
             "start_seconds": c["start_seconds"], "end_seconds": c["end_seconds"]} for c in chunks]


def call_chunks(units=None):
    units = units if units is not None else units_from_observations(observations())
    return chunk_units(units, ChunkConfig(), document_id=CALL + "@" + "a" * 64, name="call", kind="document")


class FakeMapper:
    """Retrieval stand-in: offers a fixed list of definitions, so a test does not depend on the scores."""

    def __init__(self, ws, ids):
        self.cards, self.constrained, self.ids = load_cards(ws), set(), ids

    def map_many(self, items, k=12, legs=()):
        return [{"candidates": [{"id": i, "retrievalRank": n, "retrieval": 0.5, "lexical": 0.1, "proximity": 0.4}
                                for n, i in enumerate(self.ids)], "degraded": False, "arm": "fake"} for _ in items]


class Recorder:
    """A scripted chat client that keeps every (system, user) pair it is sent."""
    available, model = True, "scripted"

    def __init__(self, decide, segments=None):
        self.decide, self.segments, self.calls = decide, segments, []

    def complete(self, system, user):
        self.calls.append((system, user))
        data = json.loads(user)
        if "turns" in data:
            return self.segments(data) if callable(self.segments) else self.segments
        if "definitions" in data:
            return json.dumps({"ids": [d["id"] for d in data["definitions"]][:3]})
        return self.decide(data)


def lk(ident, value, unit=None, relation="states_value_of", **extra):
    return {"definition_id": ident, "relation": relation, "stated_value": value, "unit": unit, "period": None,
            "entity": None, "reason": "r", **extra}


def reply(*links):
    return json.dumps({"interpretation": "The caller states facts.", "links": list(links)})


def call_v3(data):
    """A reply in today's shape (no group, no role)."""
    links = [lk(AMOUNT, v, "USD") for v in ("46.80", "879.90") if v in data["passage"]][:1]
    return reply(*links)


def call_groups(data, roles=None):
    """A reply with groups and roles, as the groups prompt asks."""
    roles = {"46.80": "reference", "879.90": "subject", **(roles or {})}
    p, links = data["passage"], []
    if "CUS10001" in p:
        links.append(lk(CUSTOMER, "CUS10001", group=1, role="subject"))
    for n, value in enumerate(("46.80", "879.90"), 1):
        if value in p:
            links.append(lk(AMOUNT, value, "USD", group=n, role=roles[value]))
    return reply(*links)


def segments_reply(data):
    return json.dumps({"segments": [{"label": label, "first_turn": n} for label, n in SEGMENTS]})


@pytest.fixture(scope="module")
def fin():
    return load_workspace("financial-services")


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in ("V2_LINK_GROUPS", "V2_CALL_SEGMENTS", "V2_INTERPRET_PROMPT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def groups(monkeypatch):
    monkeypatch.delenv("V2_CALL_SEGMENTS", raising=False)
    monkeypatch.delenv("V2_INTERPRET_PROMPT", raising=False)
    monkeypatch.setenv("V2_LINK_GROUPS", "1")


def build(ws, rows, chat, ids, tmp_path, **options):
    return build_links(ws, rows, FakeMapper(ws, ids), Interpreter(chat), EntityKeys(ws, tmp_path),
                       title=options.pop("title", "Call"), source_kind="audio", **options)


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def by_value(links):
    return {k["stated_value"]: k for k in links if k["definition_id"]}


# ---------------------------------------------------------------- T0: switches off, byte-identical prompts

SYSTEM_DIGESTS = {  # taken from the prompts before this change (2026-11-24)
    "SYSTEM": "e0d84a2db073c00a5158ddac0f0bdc972fc5dac4d36085c7f52e9cc44c4c1ff4",
    "SHORTLIST_SYSTEM": "39e414ed64d0bad98ab072ac73ce1c4ad378f5abc183c42c7becbb759742f324",
    "SYSTEM_V4": "e51ffa8064ddbd2dd52f6dfb799376986fdf5ff46a0b5d7f9b36a6a52bbe3abb",
    "SHORTLIST_SYSTEM_V3": "0b2a88f0d8dfdd5a7febdc61c6ec8c512a9d12d74c3d81676dcecd832cd9e41c",
    "RESTATE_SYSTEM": "a074b34d7ad6b08de7538587956ec1c5f1ebd8b0fc78ab49f5f2c11207deb301",
}
# (system, user) sequence of one call source in hybrid12, two_step and interp-v4, taken before this change
PROMPTS_DIGEST = "3ac8255592a1a3d90e4c4c2f76ea0cd7490e3141bd33d0901de19bed58b746e9"  # 2026-11-26: T3.1c added synonyms to the Amount definition (candidate text only; system prompts unchanged)
CHUNKS_DIGEST = "a72cedc39e292c9157f427d9f2d2555239e899fb3e2345d904f2f0f4f69ce35f"  # the synthetic call's chunks, before


def off_prompt_sequence(fin, tmp_path, monkeypatch):
    calls = []
    rows = as_rows(call_chunks())
    for variant, prompt in (("hybrid12", None), ("two_step", None), ("hybrid12", "interp-v4")):
        if prompt:
            monkeypatch.setenv("V2_INTERPRET_PROMPT", prompt)
        chat = Recorder(call_v3)
        build(fin, rows, chat, [AMOUNT, CUSTOMER, TXDATE], tmp_path, variant=variant)
        calls += chat.calls
    monkeypatch.delenv("V2_INTERPRET_PROMPT", raising=False)
    return calls


def test_t0a_system_prompts_are_unchanged(off):
    for name, expected in SYSTEM_DIGESTS.items():
        assert sha256(getattr(interp, name).encode()).hexdigest() == expected, name
    assert interp.PROMPT_VERSION == "interp-v3" and interp.SHORTLIST_VERSION == "shortlist-v2"


def test_t0b_switches_off_send_byte_identical_prompts(off, fin, tmp_path, monkeypatch):
    calls = off_prompt_sequence(fin, tmp_path, monkeypatch)
    assert len(calls) == 4 and digest(calls) == PROMPTS_DIGEST


def test_t0c_switches_off_keep_the_transcript_chunks(off):
    chunks = call_chunks()
    assert digest([[c["id"], c["text"], c["start"], c["end"], c["speaker"]] for c in chunks]) == CHUNKS_DIGEST


def test_t0d_switches_off_records_carry_no_group_and_a_group_key_is_refused_as_today(off, fin, tmp_path):
    links = build(fin, as_rows(call_chunks()), Recorder(call_v3), [AMOUNT], tmp_path)
    assert links and all("record_group" not in k and "record_role" not in k for k in links)
    assert all("modelGroup" not in k["notes"] and "segment" not in k["notes"] for k in links)
    with pytest.raises(InterpreterError):    # today: a link with extra keys is dropped, and none is left
        validate_reply(reply(lk(AMOUNT, "46.80", group=1, role="subject")), {AMOUNT})


# ---------------------------------------------------------------- T1 to T6: groups and roles

def test_t1_call_in_one_passage_has_a_reference_and_a_subject_record(groups, fin, tmp_path):
    rows = as_rows(call_chunks())
    assert len(rows) == 1                       # the whole synthetic call fits one passage when cut by length
    chat = Recorder(call_groups)
    links = build(fin, rows, chat, [AMOUNT, CUSTOMER, TXDATE], tmp_path)
    system, user = chat.calls[-1]
    assert "group" in system and "role" in system and system != interp.SYSTEM
    values = by_value(links)
    assert set(values) == {"CUS10001", "46.80", "879.90"}
    assert (values["46.80"]["record_group"], values["46.80"]["record_role"]) == (TXN + "#1", "reference")
    assert (values["879.90"]["record_group"], values["879.90"]["record_role"]) == (TXN + "#2", "subject")
    assert (values["CUS10001"]["record_group"], values["CUS10001"]["record_role"]) == (CUSTOMERS + "#1", "subject")
    assert all(k["definition_id"] == AMOUNT for k in (values["46.80"], values["879.90"]))
    assert values["46.80"]["method"].startswith("interpret:interp-v3+groups-v1+")
    assert values["46.80"]["notes"]["modelRole"] == "reference" and values["46.80"]["notes"]["modelGroup"] == 1


def test_t2_call_cut_by_segments_keeps_the_reference_in_the_identity_check(monkeypatch, fin, tmp_path):
    from semantic_pipeline_v2.call_segments import segment_units, with_segments
    monkeypatch.setenv("V2_LINK_GROUPS", "1")
    monkeypatch.setenv("V2_CALL_SEGMENTS", "1")
    monkeypatch.delenv("V2_INTERPRET_PROMPT", raising=False)
    chat = Recorder(call_groups, segments_reply)
    units, segments, status = segment_units(Interpreter(chat), units_from_observations(observations()))
    assert status["status"] == "labelled" and len(chat.calls) == 1 and [s["label"] for s in segments] == [s for s, _ in SEGMENTS]
    rows = with_segments(as_rows(call_chunks(units)), segments)
    assert [r["segment"] for r in rows] == [s for s, _ in SEGMENTS]
    assert "46.80" in rows[0]["text"] and "879.90" not in rows[0]["text"]
    links = build(fin, rows, chat, [AMOUNT, CUSTOMER, TXDATE], tmp_path)
    [first] = [json.loads(u) for _, u in chat.calls[1:] if "46.80" in json.loads(u)["passage"]]   # calls run in parallel
    assert "Segment: identity verification" in first["context"]
    amounts = [k for k in links if k["definition_id"] == AMOUNT]
    assert [(k["stated_value"], k["record_group"], k["record_role"], k["notes"]["segment"]) for k in amounts] == [
        ("46.80", TXN + "#1", "reference", "identity_verification"),
        ("879.90", TXN + "#2", "subject", "problem_statement"),
        ("879.90", TXN + "#2", "subject", "investigation")]
    assert not any("roleReview" in k["notes"] for k in links)


def test_t3_segment_and_model_role_disagree_flags_the_link(monkeypatch, fin, tmp_path):
    from semantic_pipeline_v2.call_segments import segment_units, with_segments
    monkeypatch.setenv("V2_LINK_GROUPS", "1")
    monkeypatch.setenv("V2_CALL_SEGMENTS", "1")
    chat = Recorder(lambda d: call_groups(d, {"46.80": "subject"}), segments_reply)
    units, segments, _ = segment_units(Interpreter(chat), units_from_observations(observations()))
    links = build(fin, with_segments(as_rows(call_chunks(units)), segments), chat, [AMOUNT, CUSTOMER], tmp_path)
    first = by_value(links)["46.80"]
    assert first["record_role"] == "subject" and first["status"] == "proposed"      # never silently decided
    assert first["notes"]["roleReview"] == {"segment": "identity_verification", "implied": "reference", "role": "subject"}


def test_t4_amendment_keeps_both_due_dates_with_their_roles(groups, mfg, tmp_path):
    schedule = "Order schedule: sales order 43659 is due on 12 May 2026."
    amendment = "Amendment 1: the due date of sales order 43659 moves from 12 May 2026 to 19 May 2026."

    def decide(data):
        if "moves from" in data["passage"]:
            return reply(lk(DUE, "12 May 2026", group=1, role="earlier"), lk(DUE, "19 May 2026", group=2, role="subject"))
        return reply(lk(DUE, "12 May 2026", group=1, role="subject"))

    out = []
    for n, (source, text) in enumerate((("mfg:source:schedule", schedule), ("mfg:source:amendment", amendment))):
        row = {"chunk_id": f"d{n}", "source_id": source, "source_revision": "a" * 64, "start_offset": 0,
               "end_offset": len(text), "page": 0, "text": text, "speaker": None}
        out += build(mfg, [row], Recorder(decide), [DUE], tmp_path, title="Order")
    got = [(k["source_id"].rsplit(":", 1)[1], k["stated_value"], k["record_group"], k["record_role"]) for k in out]
    assert got == [("schedule", "12 May 2026", "Sales_SalesOrderHeader#1", "subject"),
                   ("amendment", "12 May 2026", "Sales_SalesOrderHeader#1", "earlier"),
                   ("amendment", "19 May 2026", "Sales_SalesOrderHeader#2", "subject")]
    assert all(k["relation"] == "states_value_of" and k["status"] == "proposed" for k in out)


def test_t5_a_single_record_is_the_subject_whatever_the_model_said(groups, fin, tmp_path):
    text = "My last purchase was 46.80 USD at a bookshop."
    row = {"chunk_id": "s0", "source_id": CALL, "source_revision": "a" * 64, "start_offset": 0, "end_offset": len(text),
           "page": None, "text": text, "speaker": "caller"}
    [link] = build(fin, [row], Recorder(lambda d: reply(lk(AMOUNT, "46.80", "USD", group=1, role="reference"))),
                   [AMOUNT], tmp_path)
    assert (link["record_group"], link["record_role"]) == (TXN + "#1", "subject")
    assert link["notes"]["modelRole"] == "reference" and "single_record" in link["notes"]["groupCheck"]


def one_passage(fin, tmp_path, *links):
    return build(fin, as_rows(call_chunks()), Recorder(lambda d: reply(*links)), [AMOUNT, CUSTOMER, TXDATE], tmp_path)


def test_t6a_a_value_not_in_the_passage_keeps_no_group(groups, fin, tmp_path):
    links = one_passage(fin, tmp_path, lk(AMOUNT, "46.81", "USD", group=1, role="reference"),
                        lk(AMOUNT, "879.90", "USD", group=2, role="subject"))
    bad = next(k for k in links if k["stated_value"] is None)
    assert "record_group" not in bad and "record_role" not in bad and bad["notes"]["groupCheck"] == "value_not_in_passage"
    good = by_value(links)["879.90"]
    assert (good["record_group"], good["record_role"]) == (TXN + "#1", "subject")        # now the only record


def test_t6b_two_values_of_one_field_in_one_group_fall_back_as_today(groups, fin, tmp_path):
    links = one_passage(fin, tmp_path, lk(AMOUNT, "46.80", "USD", group=1, role="subject"),
                        lk(AMOUNT, "879.90", "USD", group=1, role="subject"))
    amounts = [k for k in links if k["definition_id"] == AMOUNT]
    assert len(amounts) == 1 and amounts[0]["stated_value"] == "46.80"        # the duplicate is dropped, as today
    assert "record_group" not in amounts[0] and amounts[0]["notes"]["groupCheck"] == "one_value_per_field"


def test_t6c_a_role_off_the_list_is_dropped_and_the_group_stays(groups, fin, tmp_path):
    links = one_passage(fin, tmp_path, lk(AMOUNT, "46.80", "USD", group=1, role="victim"),
                        lk(AMOUNT, "879.90", "USD", group=2, role="subject"))
    first = by_value(links)["46.80"]
    assert first["record_group"] == TXN + "#1" and "record_role" not in first
    assert "role_not_on_list" in first["notes"]["groupCheck"]


def test_t6d_a_group_that_is_not_a_number_keeps_no_group(groups, fin, tmp_path):
    [link] = [k for k in one_passage(fin, tmp_path, lk(AMOUNT, "46.80", "USD", group="A", role="reference"))
              if k["definition_id"]]
    assert "record_group" not in link and "record_role" not in link and link["notes"]["groupCheck"] == "group_not_a_number"


def test_t6e_roles_that_disagree_in_one_record_keep_no_group(groups, fin, tmp_path):
    links = one_passage(fin, tmp_path, lk(AMOUNT, "46.80", "USD", group=1, role="reference"),
                        lk(TXDATE, "today", group=1, role="subject"))
    picked = [k for k in links if k["definition_id"] in (AMOUNT, TXDATE)]
    assert picked and all("record_group" not in k and k["notes"]["groupCheck"] == "roles_disagree" for k in picked)


# ---------------------------------------------------------------- T7: segment fallback

@pytest.mark.parametrize("answer", [
    "not json",
    json.dumps({"segments": [{"label": "identity_verification", "first_turn": 0}, {"label": "closing", "first_turn": 0}]}),
    json.dumps({"segments": [{"label": "identity_verification", "first_turn": 1}]}),                  # a gap at the start
    json.dumps({"segments": [{"label": "small_talk", "first_turn": 0}]}),                             # off the list
    json.dumps({"segments": [{"label": "closing", "first_turn": 0}, {"label": "closing", "first_turn": 3}]}),
    json.dumps({"segments": [{"label": "closing", "first_turn": 0}, {"label": "investigation", "first_turn": 99}]}),
])
def test_t7_a_bad_segment_reply_keeps_todays_cut(monkeypatch, answer):
    from semantic_pipeline_v2.call_segments import segment_units
    monkeypatch.setenv("V2_CALL_SEGMENTS", "1")
    before = units_from_observations(observations())
    units, segments, status = segment_units(Interpreter(Recorder(call_v3, answer)), before)
    assert segments is None and status["status"] == "fallback" and units == before
    assert [c["id"] for c in call_chunks(units)] == [c["id"] for c in call_chunks(before)]


def test_t7_no_model_keeps_todays_cut(monkeypatch):
    from semantic_pipeline_v2.call_segments import segment_units
    before = units_from_observations(observations())
    units, segments, status = segment_units(None, before)
    assert (units, segments, status["status"]) == (before, None, "fallback")


# ---------------------------------------------------------------- T8 to T10: review

def test_t8_a_role_patch_is_checked_and_corrects_only_its_record():
    from semantic_pipeline_v2.catalog_api import apply_links, correction_key, validate_patch
    assert validate_patch("evidence_link", {"role": "reference"}) == {"role": "reference"}
    with pytest.raises(ValueError):
        validate_patch("evidence_link", {"role": "victim"})
    base = {"chunk_id": "c1", "definition_id": AMOUNT, "status": "proposed", "notes": {}}
    two = [{**base, "stated_value": "46.80", "record_group": TXN + "#1", "record_role": "subject"},
           {**base, "stated_value": "879.90", "record_group": TXN + "#2", "record_role": "subject"}]
    key = correction_key("evidence_link", {"chunkId": "c1", "definitionId": AMOUNT, "recordGroup": TXN + "#1"})
    rows = {("evidence_link", key): [{"patch": {"role": "reference"}, "actor": "admin", "at": "t", "revision": 1}]}
    first, second = apply_links(two, rows)
    assert (first["record_role"], first["status"], first["changed"]) == ("reference", "corrected", ["record_role"])
    assert second == two[1]
    plain = correction_key("evidence_link", {"chunkId": "c1", "definitionId": AMOUNT})
    approve = {("evidence_link", plain): [{"patch": {"status": "corrected"}, "actor": "admin", "at": "t", "revision": 2}]}
    assert [k["status"] for k in apply_links(two, approve)] == ["corrected", "corrected"]    # Approve all still covers both


def pg_bin():
    import os
    from pathlib import Path
    if not os.environ.get("V2_PG_BIN"):
        pytest.skip("set V2_PG_BIN for private PostgreSQL integration tests")
    return Path(os.environ["V2_PG_BIN"])


def stored(chunk, definition, value, **extra):
    return {"chunk_id": chunk, "source_id": CALL, "source_revision": "b" * 64,
            "span": {"start": 0, "end": 60, "page": None, "text": "My last purchase was 46.80 USD; the charge is 879.90 USD."},
            "definition_id": definition, "canonical_definition_id": definition, "relation": "states_value_of",
            "stated_value": value, "unit": "USD", "period": None, "entity_key": "unresolved", "interpretation": "i",
            "candidates": [definition], "scores": {}, "method": "m", "model_revision": None, "status": "proposed",
            "actor": "pipeline", "notes": {}, **extra}


def test_t9_store_migrates_and_keeps_two_records_of_one_field_in_one_chunk(tmp_path):
    two = [stored("c1", AMOUNT, "46.80", record_group=TXN + "#1", record_role="reference"),
           stored("c1", AMOUNT, "879.90", record_group=TXN + "#2", record_role="subject")]
    with review_database(tmp_path / "state", pg_bin()) as database:
        store = EvidenceLinks(database)
        store.replace("d", CALL, [stored("c0", AMOUNT, "46.80")])
        EvidenceLinks(database)                       # a second start is a no-op and keeps the rows
        [old] = store.read("d", CALL)
        assert "record_group" not in old and "record_role" not in old
        store.replace("d", CALL, two)
        got = store.read("d", CALL)
        assert [(k["stated_value"], k["record_group"], k["record_role"]) for k in got] == [
            ("46.80", TXN + "#1", "reference"), ("879.90", TXN + "#2", "subject")]
        with pytest.raises(Exception):               # one definition twice in one chunk with no group is still refused
            store.replace("d", CALL, [stored("c1", AMOUNT, "46.80"), stored("c1", AMOUNT, "879.90")])
        with pytest.raises(Exception):               # a role off the list is refused by the table
            store.replace("d", CALL, [stored("c1", AMOUNT, "46.80", record_group=TXN + "#1", record_role="victim")])


def test_t10_an_admin_sets_a_role_instead_of_removing_a_true_link(tmp_path):
    from test_catalog_graph import DATASET, OPEN, seed
    from test_workspace import running_server
    with review_database(tmp_path / "state", pg_bin()) as database, running_server(
            database, evidence_dir=tmp_path / "evidence") as call:
        definition = seed(database)
        rows = [{**stored("c-call", definition, v, record_group=g, record_role="subject"), "source_id": OPEN}
                for v, g in (("46.80", TXN + "#1"), ("879.90", TXN + "#2"))]
        EvidenceLinks(database).replace(DATASET, OPEN, rows)
        body = {"dataset": DATASET, "kind": "evidence_link", "chunkId": "c-call", "definitionId": definition,
                "recordGroup": TXN + "#1", "patch": {"role": "reference"}}
        assert call("POST", "/api/catalog-correction", body)[0] == 200
        assert call("POST", "/api/catalog-correction", {**body, "patch": {"role": "victim"}})[0] == 400
        assert call("POST", "/api/catalog-correction", {**body, "recordGroup": TXN + "#9"})[0] == 400
        links = call("GET", "/api/evidence-links?" + urlencode({"dataset": DATASET, "sourceId": OPEN}))[1]["links"]
        got = {k["stated_value"]: (k["record_role"], k["status"]) for k in links}
        assert got == {"46.80": ("reference", "corrected"), "879.90": ("subject", "proposed")}


# ---------------------------------------------------------------- T11, T12: consumers

def test_role_of_treats_a_link_without_a_role_as_the_subject():
    from semantic_pipeline_v2.evidence_links import role_of
    assert role_of({}) == "subject" and role_of({"record_role": None}) == "subject"
    assert role_of({"record_role": "reference"}) == "reference"


def test_t11_the_call_table_takes_the_subject_record(monkeypatch):
    import semantic_pipeline_v2.ask_actions as aa
    from test_output_c_sources import link
    links = [link("CustomerID", "states_value_of", "CUS10001", "corrected"),
             {**link("Amount", "states_value_of", "46.80", "corrected", unit="USD", chunk="k2"), "record_role": "reference"},
             {**link("Amount", "states_value_of", "879.90", "corrected", unit="USD", chunk="k3"), "record_role": "subject"}]

    class Ctx:
        def links(self, source_id, workspace):
            return links

    monkeypatch.setattr(aa, "_source_ids", lambda workspace, ctx, source: ["c"])
    workspace = {"id": "financial-services", "sources": [{"id": "c", "title": "Call", "kind": "audio"}]}
    plan = aa._call_plan(Ctx(), workspace, {"kind": "call", "sourceId": "c"})
    assert [(r["customer_id"], r["definition"], r["value"]) for r in plan["rows"]] == [
        ("CUS10001", "CreditCard_Txn.Amount", "879.90")]


def test_t12_pipeline_b_keeps_a_reference_link_as_a_usable_link():
    from semantic_pipeline_v2.concept_catalog import usable_links
    ref = {"status": "corrected", "definition_id": AMOUNT, "relation": "states_value_of", "record_role": "reference"}
    assert usable_links([ref]) == [ref]
