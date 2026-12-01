"""Key match cascade (plan docs/plans/2026-11-24-v2-link-groups-roles.md, section "Key match cascade", KM0 to KM10).

`V2_KEY_MATCH=1`: a value the model links to a key definition is checked against that key column, exactly, then
normalised; a value linked to a non-key definition gets a key only when it belongs to one key domain of the model.
Model replies are scripted (a test double). Key tables are small synthetic CSV files written per test; identifiers
are made up.
"""
import csv
import json

import pytest

from semantic_pipeline_v2.evidence_links import EntityKeys, build_links, to_jsonl
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import load_workspace
from test_link_groups import AMOUNT, F, M, FakeMapper, Recorder, digest, lk, reply

CUSTID, ACC_CUST, ACCNO = F + "Customers/CustomerID", F + "Accounts/CustomerID", F + "Accounts/AccountNumber"
CTYPE, ASTATUS = F + "Customers/CustomerType", F + "Accounts/Status"
SOID, SAFETY = M + "Sales_SalesOrderHeader/SalesOrderID", M + "Production_Product/SafetyStockLevel"
CUST3 = "Customers.CustomerID=CUST00003"
SWITCHES = ("V2_KEY_MATCH", "V2_LINK_GROUPS", "V2_CALL_SEGMENTS", "V2_INTERPRET_PROMPT")


@pytest.fixture(scope="module")
def fin():
    return load_workspace("financial-services")


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def km(off, monkeypatch):
    monkeypatch.setenv("V2_KEY_MATCH", "1")


def tables(folder, spec):
    """{table: {column: [values]}} as CSV files, one row per position."""
    for table, columns in spec.items():
        rows = list(zip(*columns.values()))
        with (folder / f"{table}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(columns)
            writer.writerows(rows)
    return folder


FIN_TABLES = {"Customers": {"CustomerID": ["CUST00003", "CUST00004"]},
              "Accounts": {"AccountNumber": ["1234567833450029"], "CustomerID": ["CUST00003"]}}
MFG_TABLES = {"Sales_SalesOrderHeader": {"SalesOrderID": ["707", "43659"]}, "Production_Product": {"ProductID": ["707"]}}


def build(ws, folder, text, ids, decide, chat=None):
    row = {"chunk_id": "c0", "source_id": "src:form", "source_revision": "a" * 64, "start_offset": 0,
           "end_offset": len(text), "page": 0, "text": text, "speaker": None}
    chat = chat or Recorder(decide)
    return build_links(ws, [row], FakeMapper(ws, ids), Interpreter(chat), EntityKeys(ws, folder), title="Form",
                       source_kind="document")


def keys(link):
    return [k["key"] for k in link["entity_keys"]]


def only(links, ident):
    [link] = [k for k in links if k["definition_id"] == ident]
    return link


# ---------------------------------------------------------------- KM0: switch and byte identity

def test_km0a_switch_parsing(monkeypatch):
    from semantic_pipeline_v2.key_match import key_match_enabled
    for value, on in (("1", True), ("on", True), ("TRUE", True), (" yes ", True), ("0", False), ("", False), ("off", False)):
        monkeypatch.setenv("V2_KEY_MATCH", value)
        assert key_match_enabled() is on, value
    monkeypatch.delenv("V2_KEY_MATCH")
    assert key_match_enabled() is False


def off_scenarios(fin, mfg, tmp_path):
    f, m = tables(tmp_path / "f", FIN_TABLES), tables(tmp_path / "m", MFG_TABLES)
    out = build(fin, f, "Client reference CUST-00003 asked for a limit review.", [CUSTID],
                lambda d: reply(lk(CUSTID, "CUST-00003")))
    out += build(fin, f, "IdNo: CUST-00003\nLegalName: GREAT GAMBLER", [CTYPE],
                 lambda d: reply(lk(CTYPE, None, relation="is_about", entity="CUST-00003")))
    out += build(mfg, m, "Reference 00707 was shipped late.", [SOID], lambda d: reply(lk(SOID, "00707")))
    out += build(fin, f, "Account 9999999999 was closed on request.", [ACCNO], lambda d: reply(lk(ACCNO, "9999999999")))
    return out


OFF_DIGEST = "f30f13fe46da1e079fcfba9066228ff204c9c02852e4c1d10aa92d148409ad1c"  # before the change (2026-11-24), hybrid12 as in conftest


@pytest.fixture
def folders(tmp_path):
    (tmp_path / "f").mkdir()
    (tmp_path / "m").mkdir()
    return tmp_path


def test_km0b_switch_off_records_are_unchanged_and_on_sends_the_same_prompts(off, fin, mfg, folders, monkeypatch):
    assert digest(to_jsonl(off_scenarios(fin, mfg, folders))) == OFF_DIGEST
    f = tables(folders / "f", FIN_TABLES)
    calls = {}
    for value in ("", "1"):
        monkeypatch.setenv("V2_KEY_MATCH", value)
        chat = Recorder(lambda d: reply(lk(CUSTID, "CUST-00003")))
        build(fin, f, "Client reference CUST-00003 asked for a limit review.", [CUSTID], None, chat)
        calls[value] = chat.calls
    assert calls[""] == calls["1"] and len(calls["1"]) == 1


# ---------------------------------------------------------------- KM1 to KM6: the model chose a key definition

def test_km1_exact_hit(km, fin, tmp_path):
    link = only(build(fin, tables(tmp_path, FIN_TABLES), "Customer CUST00003 asked for a limit review.", [CUSTID],
                      lambda d: reply(lk(CUSTID, "CUST00003"))), CUSTID)
    assert CUST3 in keys(link) and link["stated_value"] == "CUST00003"
    assert link["notes"]["keyMatch"] == [{"step": "exact", "key": CUST3, "value": "CUST00003"}]


def test_km2_normalised_hit_keeps_the_written_value(off, fin, tmp_path, monkeypatch):
    folder = tables(tmp_path, FIN_TABLES)
    text = "Client reference CUST-00003 asked for a limit review."
    before = only(build(fin, folder, text, [CUSTID], lambda d: reply(lk(CUSTID, "CUST-00003"))), CUSTID)
    assert before["entity_key"] == "unresolved" and "keyMatch" not in before["notes"]
    monkeypatch.setenv("V2_KEY_MATCH", "1")
    link = only(build(fin, folder, text, [CUSTID], lambda d: reply(lk(CUSTID, "CUST-00003"))), CUSTID)
    assert keys(link) == [CUST3] and link["entity_key"] == CUST3
    assert (link["stated_value"], link["relation"]) == ("CUST-00003", "states_value_of")
    assert link["notes"]["keyMatch"] == [{"step": "normalised", "key": CUST3, "value": "CUST-00003"}]


def test_km3_two_normalised_candidates_attach_nothing(km, fin, tmp_path):
    folder = tables(tmp_path, {**FIN_TABLES, "Customers": {"CustomerID": ["CUST00003", "CUST0003"]}})
    link = only(build(fin, folder, "Client reference CUST-3 asked for a limit review.", [CUSTID],
                      lambda d: reply(lk(CUSTID, "CUST-3"))), CUSTID)
    assert link["entity_key"] == "unresolved"
    assert link["notes"]["keyMatch"] == [{"step": "none", "reason": "several_matches", "value": "CUST-3",
                                          "column": "Customers.CustomerID", "candidates": ["CUST00003", "CUST0003"]}]


def test_km4_an_account_number_absent_from_the_table_attaches_nothing(off, fin, tmp_path, monkeypatch):
    folder = tables(tmp_path, FIN_TABLES)
    text = "Account 9999999999 was closed on request."
    before = only(build(fin, folder, text, [ACCNO], lambda d: reply(lk(ACCNO, "9999999999"))), ACCNO)
    monkeypatch.setenv("V2_KEY_MATCH", "1")
    link = only(build(fin, folder, text, [ACCNO], lambda d: reply(lk(ACCNO, "9999999999"))), ACCNO)
    assert link["entity_key"] == "unresolved"
    assert link["notes"].pop("keyMatch") == [{"step": "none", "reason": "not_in_column", "value": "9999999999",
                                              "column": "Accounts.AccountNumber"}]
    assert link == before                                    # otherwise the link stays as it is today


@pytest.mark.parametrize("written, step", [("707", "exact"), ("00707", "normalised")])
def test_km5_an_integer_linked_to_a_key_is_checked_against_that_column_only(km, mfg, tmp_path, written, step):
    link = only(build(mfg, tables(tmp_path, MFG_TABLES), f"Reference {written} was shipped late.", [SOID],
                      lambda d: reply(lk(SOID, written))), SOID)
    assert keys(link) == ["Sales_SalesOrderHeader.SalesOrderID=707"]           # never the product with ID 707
    assert link["notes"]["keyMatch"] == [{"step": step, "key": "Sales_SalesOrderHeader.SalesOrderID=707", "value": written}]


def test_km6_an_integer_linked_to_a_non_key_field_is_never_attached(km, mfg, tmp_path):
    link = only(build(mfg, tables(tmp_path, MFG_TABLES), "Safety stock level 707 for the frame.", [SAFETY],
                      lambda d: reply(lk(SAFETY, "707", entity="707"))), SAFETY)
    assert link["entity_key"] == "unresolved" and "keyMatch" not in link["notes"]


# ---------------------------------------------------------------- KM7 to KM9: unique key domain

def test_km7_the_idno_case_gets_the_customer_key_by_its_unique_domain(off, fin, tmp_path, monkeypatch):
    folder = tables(tmp_path, FIN_TABLES)
    text = "IdNo: CUST-00003\nLegalName: GREAT GAMBLER"
    decide = lambda d: reply(lk(CTYPE, None, relation="is_about", entity="CUST-00003"))  # noqa: E731
    assert only(build(fin, folder, text, [CTYPE], decide), CTYPE)["entity_key"] == "unresolved"
    monkeypatch.setenv("V2_KEY_MATCH", "1")
    link = only(build(fin, folder, text, [CTYPE], decide), CTYPE)
    assert keys(link) == [CUST3] and link["relation"] == "is_about" and link["stated_value"] is None
    assert link["notes"]["keyMatch"] == [{"step": "unique_domain", "key": CUST3, "value": "CUST-00003"}]


def test_km7b_plain_digits_never_take_the_unique_domain_path(km, fin, tmp_path):
    link = only(build(fin, tables(tmp_path, FIN_TABLES), "IdNo: 1234567833450029", [CTYPE],
                      lambda d: reply(lk(CTYPE, None, relation="is_about", entity="1234567833450029"))), CTYPE)
    assert link["entity_key"] == "unresolved" and "keyMatch" not in link["notes"]


def test_km8_a_foreign_key_copy_resolves_to_the_home_table(km, fin, tmp_path):
    folder = tables(tmp_path, FIN_TABLES)
    link = only(build(fin, folder, "Owner cust 3 holds this account.", [ACC_CUST],
                      lambda d: reply(lk(ACC_CUST, "cust 3"))), ACC_CUST)
    assert link["canonical_definition_id"] == CUSTID and keys(link) == [CUST3]
    assert link["notes"]["keyMatch"] == [{"step": "normalised", "key": CUST3, "value": "cust 3"}]
    other = only(build(fin, folder, "Status of the account of CUST-00003: active.", [ASTATUS],
                       lambda d: reply(lk(ASTATUS, "active", entity="CUST-00003"))), ASTATUS)
    assert keys(other) == [CUST3]                    # the copy on the account table is no second domain
    assert other["notes"]["keyMatch"] == [{"step": "unique_domain", "key": CUST3, "value": "CUST-00003"}]


def test_km9_a_value_in_two_key_domains_attaches_nothing(km, fin, tmp_path):
    folder = tables(tmp_path, {"Customers": {"CustomerID": ["AB123"]}, "RelationshipManagers": {"RMID": ["AB123"]}})
    link = only(build(fin, folder, "Reference AB-123 on file.", [CTYPE],
                      lambda d: reply(lk(CTYPE, None, relation="is_about", entity="AB-123"))), CTYPE)
    assert link["entity_key"] == "unresolved"
    assert link["notes"]["keyMatch"] == [{"step": "none", "reason": "several_domains", "value": "AB-123",
                                          "candidates": ["Customers.CustomerID=AB123", "RelationshipManagers.RMID=AB123"]}]


# ---------------------------------------------------------------- KM10: with stated records

def test_km10_the_key_belongs_to_the_record_group_of_its_table(km, fin, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_GROUPS", "1")
    links = build(fin, tables(tmp_path, FIN_TABLES), "Customer CUST-00003 paid 46.80 USD.", [CUSTID, AMOUNT],
                  lambda d: reply(lk(CUSTID, "CUST-00003", group=1, role="subject"),
                                  lk(AMOUNT, "46.80", "USD", group=1, role="subject")))
    link = only(links, CUSTID)
    assert link["record_group"] == "Customers#1" and CUST3 in keys(link)
    assert link["notes"]["keyMatch"] == [{"step": "normalised", "key": CUST3, "value": "CUST-00003",
                                          "group": "Customers#1"}]
    assert only(links, AMOUNT)["record_group"] == "CreditCard_Txn#1"
    assert json.loads(json.dumps(links))                     # records stay plain JSON


def test_km3b_punctuation_never_joins_two_digit_runs(km, fin, tmp_path):
    from semantic_pipeline_v2.key_match import norm
    assert norm("CUST-00003") == norm("cust 3") == norm("CUST00003") and norm("SGLO000032") != norm("SG-Lo-00003-2")
    folder = tables(tmp_path, {**FIN_TABLES, "Accounts": {"AccountNumber": ["SG-Lo-00003-2"], "CustomerID": ["CUST00003"]}})
    link = only(build(fin, folder, "Account SGLO000032 was closed on request.", [ACCNO],
                      lambda d: reply(lk(ACCNO, "SGLO000032"))), ACCNO)    # found by the benchmark on the real tables
    assert link["entity_key"] == "unresolved" and link["notes"]["keyMatch"][0]["reason"] == "not_in_column"


# ---------------------------------------------------------------- an identifier spoken in a recording: exact only

@pytest.mark.parametrize("speaker, written, attached", [
    ("caller", "CUST-00003", []), ("caller", "CUST0000E", []), ("caller", "CUST00003", [CUST3]), (None, "CUST-00003", [CUST3])])
@pytest.mark.parametrize("ident", [CUSTID, CTYPE])
def test_km11_a_spoken_identifier_attaches_only_exactly(km, fin, tmp_path, monkeypatch, speaker, written, attached, ident):
    monkeypatch.setenv("V2_KEY_JUDGE", "1")
    text = f"My ID is {written}."
    asked = []

    class Judge(Recorder):
        def complete(self, system, user):
            if "real_key" in json.loads(user):
                asked.append(user)
                return json.dumps({"answer": "yes", "reason": "r"})
            return super().complete(system, user)
    row = {"chunk_id": "c0", "source_id": "src:call", "source_revision": "a" * 64, "start_offset": 0,
           "end_offset": len(text), "page": None, "text": text, "speaker": speaker, "start_seconds": 1.0 if speaker else None}
    chat = Judge(lambda d: reply(lk(ident, written, entity=written)))
    out = only(build_links(fin, [row], FakeMapper(fin, [ident]), Interpreter(chat), EntityKeys(fin, tables(tmp_path, FIN_TABLES)),
                           title="Call", source_kind="audio" if speaker else "document"), ident)
    assert keys(out) == attached and not (speaker and asked)
