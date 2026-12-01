"""Pipeline A round 2 (plan docs/plans/2026-11-25-v2-pipeline-a-round2.md): fixes A1 to A6 (`V2_LINK_ROUND2`) and the
five accuracy measures B1 to B5. Replies are scripted (a test double); texts, identifiers and tables are made up."""
import json

import pytest

from semantic_pipeline_v2 import interpreter as interp
from semantic_pipeline_v2 import link_measures as lm
from semantic_pipeline_v2.call_segments import segment_units, with_segments
from semantic_pipeline_v2.chunk_index import units_from_observations
from semantic_pipeline_v2.definition_cards import load_cards
from semantic_pipeline_v2.evidence_links import EntityKeys, build_links, role_of
from semantic_pipeline_v2.interpreter import CachedChat, ChatCache, Interpreter, MistralChat, validate_shortlist
from semantic_pipeline_v2.workspace import load_workspace
from test_key_match import ACCNO, CTYPE, CUST3, CUSTID, FIN_TABLES, MFG_TABLES, SAFETY, SOID, keys, only, tables
from test_link_groups import (AMOUNT, CUSTOMER, TXDATE, FakeMapper, Recorder, as_rows, call_chunks, call_groups, lk,
                              observations, reply, segments_reply)

NAMES = ("V2_LINK_ROUND2", "V2_LINK_GROUPS", "V2_CALL_SEGMENTS", "V2_KEY_MATCH", "V2_INTERPRET_PROMPT", "V2_AGREE_K",
         "V2_AGREE_RULE", "V2_AGREE_SHORTLIST", "V2_SHORTLIST_MODEL", "V2_DECISION_MODEL", "V2_SHORTLIST_MAX",
         "V2_LINK_VERIFY", "V2_KEY_JUDGE")


@pytest.fixture(scope="module")
def fin():
    return load_workspace("financial-services")


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def r2(off, monkeypatch):
    monkeypatch.setenv("V2_LINK_ROUND2", "1")
    monkeypatch.setenv("V2_LINK_GROUPS", "1")


def build(ws, folder, texts, ids, decide, segments=()):
    texts = [texts] if isinstance(texts, str) else texts
    rows = [{"chunk_id": f"c{n}", "source_id": "src:x", "source_revision": "a" * 64, "start_offset": 0,
             "end_offset": len(t), "page": 0, "text": t, "speaker": None,
             **({"segment": segments[n]} if n < len(segments) and segments[n] else {})} for n, t in enumerate(texts)]
    chat = decide if hasattr(decide, "complete") else Recorder(decide)
    return build_links(ws, rows, FakeMapper(ws, ids), Interpreter(chat), EntityKeys(ws, folder), title="T", source_kind="document")


def amounts(links):
    return {k["stated_value"]: k for k in links if k["definition_id"] == AMOUNT}


# ---------------------------------------------------------------- A1: the role by code

def say(role, *values):
    return lambda d: reply(*[lk(AMOUNT, v, group=1, role=role) for v in values if v in d["passage"]])


def test_a1_a_transaction_of_the_identity_check_is_a_reference_whatever_the_model_says(r2, fin, tmp_path):
    out = build(fin, tmp_path, ["My last purchase was 46.80.", "There is a charge of 879.90 I did not make."], [AMOUNT],
                say("subject", "46.80", "879.90"), ["identity_verification", "problem_statement"])
    a = amounts(out)
    assert role_of(a["46.80"]) == "reference" and a["46.80"]["notes"]["modelRole"] == "subject"
    assert role_of(a["879.90"]) == "subject" and a["46.80"]["record_group"] != a["879.90"]["record_group"]


def test_a1_the_only_record_is_a_reference_too_and_never_merges_into_another_segment(r2, fin, tmp_path):
    [only_one] = build(fin, tmp_path, "My last purchase was 46.80.", [AMOUNT], say("subject", "46.80"), ["identity_verification"])
    assert role_of(only_one) == "reference"
    out = build(fin, tmp_path, ["I paid 46.80 last time.", "It was on 3 May 2026."], [AMOUNT, TXDATE], lambda d: reply(
        lk(AMOUNT, "46.80", group=1, role="subject") if "46.80" in d["passage"] else
        lk(TXDATE, "3 May 2026", group=1, role="subject")), ["identity_verification", "investigation"])
    assert [role_of(k) for k in out] == ["reference", "subject"]


def test_a1_the_customer_record_and_other_segments_keep_the_model_role(r2, fin, tmp_path):
    out = build(fin, tmp_path, "My customer ID is CUS10001.", [CUSTOMER],
                lambda d: reply(lk(CUSTOMER, "CUS10001", group=1, role="subject")), ["identity_verification"])
    assert role_of(out[0]) == "subject"
    out = build(fin, tmp_path, ["The old price was 10.50.", "Now it is 12.50."], [AMOUNT], lambda d: reply(
        lk(AMOUNT, "10.50", group=1, role="earlier") if "10.50" in d["passage"] else
        lk(AMOUNT, "12.50", group=1, role="subject")), ["investigation", "investigation"])
    assert [role_of(k) for k in out] == ["earlier", "subject"]


def test_a1_whole_call_with_segments(r2, fin, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_CALL_SEGMENTS", "1")
    chat = Recorder(lambda d: call_groups(d, {"46.80": "subject"}), segments_reply)
    it = Interpreter(chat)
    units, segments, status = segment_units(it, units_from_observations(observations()))
    assert status["status"] == "labelled"
    rows = with_segments(as_rows(call_chunks(units)), segments)
    out = build_links(fin, rows, FakeMapper(fin, [AMOUNT, CUSTOMER]), it, EntityKeys(fin, tmp_path), title="Call", source_kind="audio")
    a = [(k["stated_value"], role_of(k)) for k in out if k["definition_id"] == AMOUNT]
    assert ("46.80", "reference") in a and ("879.90", "subject") in a and ("46.80", "subject") not in a


# ---------------------------------------------------------------- A2: checks per link

def test_a2_a_failed_value_strips_only_its_own_link(r2, fin, tmp_path):
    out = build(fin, tmp_path, "The charge was 46.80.", [AMOUNT, TXDATE], lambda d: reply(
        lk(AMOUNT, "46.80", group=1, role="subject"), lk(TXDATE, "9 June 2030", group=1, role="subject")))
    a, t = only(out, AMOUNT), only(out, TXDATE)
    assert a["record_group"] == "CreditCard_Txn#1" and a["record_role"] == "subject"
    assert "record_group" not in t and t["notes"]["groupCheck"] == "value_not_in_passage"


def test_a2_two_values_of_one_field_strip_only_that_field(r2, fin, tmp_path):
    out = build(fin, tmp_path, "46.80 and 12.10 on 3 May 2026.", [AMOUNT, TXDATE], lambda d: reply(
        lk(AMOUNT, "46.80", group=1, role="subject"), lk(AMOUNT, "12.10", group=1, role="subject"),
        lk(TXDATE, "3 May 2026", group=1, role="subject")))
    assert only(out, TXDATE)["record_group"] == "CreditCard_Txn#1"
    assert all("record_group" not in k for k in out if k["definition_id"] == AMOUNT)


# ---------------------------------------------------------------- A3: one identifier is one record

def ids(*values):
    return lambda d: reply(*[lk(CUSTOMER, v, group=1, role="subject") for v in values if v in d["passage"]])


def test_a3_the_same_identifier_far_apart_is_one_record(r2, fin, tmp_path):
    texts = ["My ID is CUS10001.", "Nothing here.", "Nothing.", "Nothing at all.", "So CUS10001, thank you."]
    out = [k for k in build(fin, tmp_path, texts, [CUSTOMER], ids("CUS10001")) if k["definition_id"]]
    assert len(out) == 2 and {k["record_group"] for k in out} == {"Customers#1"}


def test_a3_another_identifier_is_another_record_and_spellings_are_not_merged(r2, fin, tmp_path):
    texts = ["My ID is CUS10001.", "Hers is CUS10002.", "His is CUS-10001.", "Again CUS10001."]
    out = build(fin, tmp_path, texts, [CUSTOMER], ids("CUS10001", "CUS10002", "CUS-10001"))
    assert [k["record_group"] for k in out] == ["Customers#1", "Customers#2", "Customers#3", "Customers#1"]


# ---------------------------------------------------------------- A4: an allegation is not a record

def test_a4_an_allegation_gets_no_record_and_no_subject_role(r2, fin, tmp_path):
    out = build(fin, tmp_path, ["He claims that 900 was taken.", "The charge is 879.90."], [AMOUNT], say("subject", "900", "879.90"))
    a = amounts(out)
    assert "allegation_is_not_a_recorded_value" in a["900"]["notes"]["guards"]
    assert "record_group" not in a["900"] and "record_role" not in a["900"] and role_of(a["900"]) != "subject"
    assert a["879.90"]["record_group"] == "CreditCard_Txn#1"


@pytest.mark.parametrize("text, record", [("There is a charge of almost $900.", False), ("大约 900 被扣。", False),
                                          ("A charge of 900, so almost $900 in all.", True), ("The charge is 900.", True)])
def test_a4_an_approximate_amount_is_not_a_record(r2, fin, tmp_path, text, record):
    out = amounts(build(fin, tmp_path, text, [AMOUNT], say("subject", "900")))["900"]
    assert ("record_group" in out) is record and (role_of(out) == "subject") is record
    assert record or out["notes"]["noRecord"] == "approximate"


def test_a4_the_hedge_may_be_inside_the_value_the_model_copied(r2, fin, tmp_path):
    out = amounts(build(fin, tmp_path, "A charge of almost $900.", [AMOUNT], say("subject", "almost $900")))["almost $900"]
    assert "record_group" not in out and out["notes"]["noRecord"] == "approximate"


# ---------------------------------------------------------------- A5 and A6: key attachment and identity

def test_a5_a_key_on_a_link_of_another_definition_flags_the_definition(r2, fin, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_KEY_MATCH", "1")
    f = tables(tmp_path, FIN_TABLES)
    out = only(build(fin, f, "IdNo: CUST-00003", [CTYPE], lambda d: reply(
        lk(CTYPE, None, relation="is_about", entity="CUST-00003"))), CTYPE)
    assert CUST3 in keys(out) and out["notes"]["definitionReview"]["key"] == CUST3
    out = only(build(fin, f, "Customer CUST00003.", [CUSTID], lambda d: reply(lk(CUSTID, "CUST00003"))), CUSTID)
    assert "definitionReview" not in out["notes"]


def test_a6_identity_comes_from_the_definition_text_not_from_the_table_name(r2, fin, mfg, tmp_path):
    cards = load_cards(fin)
    assert lm.identity_restricted(cards[CUSTID])
    assert not lm.identity_restricted({**cards[CUSTID], "description": "A key."})
    assert lm.identity_restricted({**cards[AMOUNT], "description": "Needs a separately reviewed identity decision."})
    assert not any(lm.identity_restricted(c) for c in (cards[AMOUNT], load_cards(mfg)[SOID]))


def test_a6_code_marks_an_identity_link_and_never_approves_it(r2, fin, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_KEY_MATCH", "1")
    f = tables(tmp_path, FIN_TABLES)
    out = only(build(fin, f, "Customer CUST00003.", [CUSTID], lambda d: reply(lk(CUSTID, "CUST00003"))), CUSTID)
    assert out["notes"]["identityReview"] and out["status"] == "proposed"
    other = only(build(fin, f, "IdNo: CUST00003", [CTYPE], lambda d: reply(lk(CTYPE, None, relation="is_about", entity="CUST00003"))), CTYPE)
    assert other["notes"]["identityReview"] and other["status"] == "proposed"   # the attached key is restricted
    plain = build(fin, f, "The charge is 12.00.", [AMOUNT], lambda d: reply(lk(AMOUNT, "12.00", group=1, role="subject")))
    assert "identityReview" not in plain[0]["notes"]


# ---------------------------------------------------------------- R0: everything off

def test_r0_round2_switches_are_off_by_default(off, fin, tmp_path):
    it = Interpreter(Recorder(None))
    assert not lm.round2() and it.agree == 1 and it.shortlist_max == 5 and it.verify == "" and not lm.judge_enabled()
    chat = Recorder(lambda d: reply(lk(AMOUNT, "46.80")))
    out = build(fin, tmp_path, "The charge was 46.80.", [AMOUNT], chat)
    assert len(chat.calls) == 1 and not {"verify", "agreement", "identityReview", "definitionReview"} & set(out[0]["notes"])


# ---------------------------------------------------------------- B1: agreement

class Samples(Recorder):
    """Answers differ by sample, as a real repeated call may."""

    def __init__(self, replies):
        super().__init__(None)
        self.replies, self.seen = replies, []

    def complete(self, system, user, sample=0):
        self.seen.append(sample)
        return self.replies[sample]


def votes(monkeypatch, k, rule="majority"):
    monkeypatch.setenv("V2_AGREE_K", str(k))
    monkeypatch.setenv("V2_AGREE_RULE", rule)


A, T = (lk(AMOUNT, "46.80"), lk(TXDATE, "3 May 2026"))
TEXT = "The charge was 46.80 on 3 May 2026."


@pytest.mark.parametrize("rule, want", [("majority", {AMOUNT, TXDATE}), ("unanimous", {AMOUNT})])
def test_b1_the_links_that_agree_are_kept(off, fin, tmp_path, monkeypatch, rule, want):
    votes(monkeypatch, 3, rule)
    chat = Samples([reply(A, T), reply(A), reply(T, A)])
    out = build(fin, tmp_path, TEXT, [AMOUNT, TXDATE], chat)
    assert {k["definition_id"] for k in out} == want and sorted(chat.seen) == [0, 1, 2]


def test_b1_a_value_needs_a_majority_and_the_passage(off, fin, tmp_path, monkeypatch):
    votes(monkeypatch, 3)
    text = "Charges of 46.80 and 12.10 and 7.00."
    [k] = build(fin, tmp_path, text, [AMOUNT], Samples([reply(lk(AMOUNT, v)) for v in ("46.80", "12.10", "12.10")]))
    assert k["stated_value"] == "12.10"
    [k] = build(fin, tmp_path, text, [AMOUNT], Samples([reply(lk(AMOUNT, v)) for v in ("46.80", "12.10", "7.00")]))
    assert k["stated_value"] is None and k["relation"] == "is_about"
    [k] = build(fin, tmp_path, text, [AMOUNT], Samples([reply(lk(AMOUNT, "99.99"))] * 3))
    assert k["stated_value"] is None    # three agree, the code check still decides


def test_b1_no_agreement_is_an_abstention_and_a_bad_reply_is_an_empty_vote(off, fin, tmp_path, monkeypatch):
    votes(monkeypatch, 3)
    [k] = build(fin, tmp_path, TEXT, [AMOUNT, TXDATE], Samples([reply(A), "not json", reply()]))
    assert k["definition_id"] is None and k["status"] == "proposed"
    [k] = build(fin, tmp_path, TEXT, [AMOUNT, TXDATE], Samples(["bad"] * 3))
    assert k["status"] == "degraded"


def test_b1_a_repeat_reaches_the_model_with_its_own_seed(tmp_path):
    class Live:
        available, model = True, "m"

        def __init__(self):
            self.n = []

        def complete(self, system, user, sample=0):
            self.n.append(sample)
            return f"r{sample}"
    live = Live()
    chat = CachedChat(ChatCache(tmp_path), live)
    assert [chat.complete("s", "u"), chat.complete("s", "u", sample=1), chat.complete("s", "u", sample=1)] == ["r0", "r1", "r1"]
    assert live.n == [0, 1]
    sent = []

    class Opener:
        def open(self, request, timeout):
            sent.append(json.loads(request.data))
            raise OSError
    for n in (0, 2):
        with pytest.raises(interp.ChatError):
            MistralChat("k", opener=Opener()).complete("s", "u", sample=n)
    assert [b["random_seed"] for b in sent] == [0, 2] and {b["temperature"] for b in sent} == {0}


def test_b1_the_shortlist_votes_too(off, fin, monkeypatch):
    votes(monkeypatch, 3)
    monkeypatch.setenv("V2_AGREE_SHORTLIST", "1")
    cards = load_cards(fin)
    it = Interpreter(Samples([json.dumps({"ids": i}) for i in ([AMOUNT, TXDATE], [TXDATE], [TXDATE, CUSTOMER])]))
    assert it.shortlist("p", "c", [cards[i] for i in (AMOUNT, TXDATE, CUSTOMER)]) == [TXDATE]


# ---------------------------------------------------------------- B2, B3: model per call, wider shortlist

def test_b2_each_call_goes_to_its_own_model(off, fin, tmp_path, monkeypatch):
    used = []

    class Chat(Recorder):
        def __init__(self, model="small"):
            super().__init__(lambda d: reply(A))
            self.model = model

        def with_model(self, model):
            return Chat(model)

        def complete(self, system, user):
            used.append(self.model)
            return super().complete(system, user)
    monkeypatch.setenv("V2_CANDIDATE_VARIANT", "two_step")
    for env, want in (({}, ["small", "small"]), ({"V2_SHORTLIST_MODEL": "big"}, ["big", "small"]),
                      ({"V2_SHORTLIST_MODEL": "", "V2_DECISION_MODEL": "big"}, ["small", "big"])):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        used.clear()
        out = build(fin, tmp_path, TEXT, [AMOUNT], Chat())
        assert used == want and out[0]["model_revision"] == want[1]


@pytest.mark.parametrize("n, word", [(8, "eight"), (10, "ten")])
def test_b3_a_wider_shortlist(off, fin, monkeypatch, n, word):
    monkeypatch.setenv("V2_SHORTLIST_MAX", str(n))
    cards = list(load_cards(fin).values())[:12]
    chat = Samples([json.dumps({"ids": [c["id"] for c in cards[:n]]})])
    it = Interpreter(chat)
    sent = []
    it._ask, ask = (lambda system, user, **k: (sent.append(system), ask(system, user, **k))[1]), it._ask
    assert len(it.shortlist("p", "c", cards)) == n and f"at most {word} ids" in sent[0] and "at most five" not in sent[0]
    with pytest.raises(interp.InterpreterError):
        validate_shortlist(json.dumps({"ids": [c["id"] for c in cards[:n + 1]]}), {c["id"] for c in cards}, n)


# ---------------------------------------------------------------- B4: verification

class Verdicts(Recorder):
    def __init__(self, decide, verdict):
        super().__init__(decide)
        self.verdict, self.asked = verdict, []

    def complete(self, system, user):
        data = json.loads(user)
        if "claim" in data:
            self.asked.append(data)
            return self.verdict(data)
        return super().complete(system, user)


def verdict(d):
    return json.dumps({"answer": "no" if d["claim"]["value"] == "46.80" else "yes", "reason": "r"})


def test_b4_no_drops_or_notes(off, fin, tmp_path, monkeypatch):
    for mode, want in (("drop", {TXDATE}), ("note", {AMOUNT, TXDATE})):
        monkeypatch.setenv("V2_LINK_VERIFY", mode)
        chat = Verdicts(lambda d: reply(A, T), verdict)
        out = build(fin, tmp_path, TEXT, [AMOUNT, TXDATE], chat)
        assert {k["definition_id"] for k in out} == want and len(chat.asked) == 2
        if mode == "note":
            assert only(out, AMOUNT)["notes"]["verify"] == "no" and only(out, AMOUNT)["status"] == "proposed"


def test_b4_all_dropped_is_an_abstention_and_a_bad_answer_keeps_the_link(off, fin, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "drop")
    [k] = build(fin, tmp_path, TEXT, [AMOUNT], Verdicts(lambda d: reply(A), verdict))
    assert k["definition_id"] is None and [w["definition_id"] for w in k["notes"]["withdrawn"]] == [AMOUNT]
    [k] = build(fin, tmp_path, TEXT, [AMOUNT], Verdicts(lambda d: reply(A), lambda d: "perhaps"))
    assert k["definition_id"] == AMOUNT and k["notes"]["verify"] == "no answer"


# ---------------------------------------------------------------- B5: the judge for near-miss keys

class Judge(Recorder):
    def __init__(self, decide, yes):
        super().__init__(decide)
        self.yes, self.asked = yes, []

    def complete(self, system, user):
        data = json.loads(user)
        if "real_key" in data:
            self.asked.append(data["real_key"])
            return json.dumps({"answer": "yes" if data["real_key"] in self.yes else "no", "reason": "r"})
        return super().complete(system, user)


@pytest.mark.parametrize("yes, attached", [(["CUST00003"], [CUST3]), ([], []), (["CUST00003", "CUST00004"], [])])
def test_b5_exactly_one_yes_attaches(off, fin, tmp_path, monkeypatch, yes, attached):
    monkeypatch.setenv("V2_KEY_MATCH", "1")
    monkeypatch.setenv("V2_KEY_JUDGE", "1")
    chat = Judge(lambda d: reply(lk(CUSTID, "CUST0000E")), yes)
    out = only(build(fin, tables(tmp_path, FIN_TABLES), "Client CUST0000E.", [CUSTID], chat), CUSTID)
    assert keys(out) == attached and set(chat.asked) <= {"CUST00003", "CUST00004"} and "CUST00003" in chat.asked
    [note] = out["notes"]["keyMatch"]
    assert note["step"] == ("judge" if attached else "none") and out["status"] == "proposed"
    if not attached:
        assert note["reason"] == ("judge_several" if yes else "judge_none")
    assert out["stated_value"] == "CUST0000E"


def test_b5_nothing_near_and_nothing_off_make_no_call(off, fin, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_KEY_MATCH", "1")
    f = tables(tmp_path, FIN_TABLES)
    chat = Judge(lambda d: reply(lk(CUSTID, "CVST00003")), ["CUST00003"])
    build(fin, f, "Client CVST00003.", [CUSTID], chat)
    assert chat.asked == []                       # the judge is off
    monkeypatch.setenv("V2_KEY_JUDGE", "1")
    chat = Judge(lambda d: reply(lk(CUSTID, "ZZ99871X")), ["CUST00003"])
    build(fin, f, "Client ZZ99871X.", [CUSTID], chat)
    assert chat.asked == []
