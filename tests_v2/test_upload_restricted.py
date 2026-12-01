"""Plan 2026-11-28-v2-upload-restricted-access: Part A (an admin opens an uploaded file to restricted readers) and
Part B (longer pre-defined restriction lists). Cases UR-A1 to UR-A7 and UR-B1 to UR-B4. Fakes and synthetic values only."""

from base64 import b64encode
from hashlib import sha256
import json
import time
from urllib.parse import urlencode

import pytest

from semantic_pipeline_v2 import access
from test_original_text import ACCOUNT, DATASET as FS, NRIC, TEXT, Running
from test_uploads import D, PDF, db, linked as _linked, serving, session, stage as _stage  # noqa: F401

PDF2 = b"%PDF-1.7\nSynthetic second upload"
U2 = sha256(PDF2).hexdigest()
S1, S2 = f"{D}:source:local-{sha256(PDF).hexdigest()}", f"{D}:source:local-{U2}"


def put(call, payload, **extra):
    """Stage, link and add one file; `extra` goes into the add body."""
    sha = sha256(payload).hexdigest()
    assert _stage(call, payload)[0] == 200
    status, out = call("POST", "/api/upload/link", {"dataset": D, "uploadId": sha})
    assert status == 202, out
    for _ in range(200):
        if call("GET", "/api/upload?" + urlencode({"dataset": D, "id": sha}))[1]["state"] == "linked":
            break
        time.sleep(.05)
    return call("POST", "/api/upload/add", {"dataset": D, "uploadId": sha, **extra})


@pytest.fixture
def acc(db):
    access.initialize_access(db)
    return db


def withheld(db, user):
    return set(json.loads(db.sql(access._USERS + f" WHERE u.id = '{user}';"))["withheld"])


def reads(call, sid, headers):
    q = urlencode({"dataset": D, "sourceId": sid})
    return {p: call("GET", f"/api/{p}?{q}", None, headers)[0] for p in ("chunks", "evidence-links", "original-info", "original-text")}


def test_ur_a1_default_is_closed(db, tmp_path):
    with serving(db, tmp_path) as call:
        assert put(call, PDF)[0] == 200
        assert db.sql("SELECT open_to_restricted FROM v2_uploaded_source;") == "f"
        restricted = session(call, "manufacturing_restricted")
        assert S1 in withheld(db, "manufacturing_restricted")
        assert set(reads(call, S1, restricted).values()) == {403}


def test_ur_a2_a_file_opened_to_restricted_readers(db, tmp_path):
    with serving(db, tmp_path) as call:
        assert put(call, PDF, openToRestricted=True)[0] == 200
        assert db.sql("SELECT open_to_restricted FROM v2_uploaded_source;") == "t"
        restricted = session(call, "manufacturing_restricted")
        assert S1 not in withheld(db, "manufacturing_restricted")
        got = reads(call, S1, restricted)
        assert got["chunks"] == got["evidence-links"] == got["original-info"] == 200
        assert got["original-text"] == 415                        # passed the gate; a PDF has no text
        assert S1 in {s["id"] for d in call("GET", "/api/workspace", None, restricted)[1]["datasets"] for s in d["sources"]}
        # the other restricted account and another dataset stay closed
        assert call("GET", "/api/chunks?" + urlencode({"dataset": D, "sourceId": S1}), None, session(call, "finance_restricted"))[0] == 403


def test_ur_a2_masks_stay_for_an_opened_file(tmp_path, db, acc):
    sid = f"{FS}:source:local-{'a' * 64}"
    db.sql("INSERT INTO v2_uploaded_source (dataset, sha256, source_id, title, mime, bytes, actor, state, open_to_restricted) "
           f"VALUES ('{FS}', '{'a' * 64}', '{sid}', 't', 'application/pdf', 1, 'admin', 'ready', true);")
    with Running(db, tmp_path) as run:
        ws = run.server.workspaces[FS]
        ws["sources"] = [*ws["sources"], {"id": sid, "title": "t", "kind": "pdf", "uploaded": True, "examples": []}]
        run.put(sid, "note.md", TEXT.encode())
        restricted = session(run.call, "finance_restricted")
        status, out = run.text(sid, restricted)
        assert status == 200 and ACCOUNT not in out["text"] and NRIC not in out["text"]


def test_ur_a3_two_files_one_open(db, tmp_path):
    with serving(db, tmp_path) as call:
        assert put(call, PDF, openToRestricted=True)[0] == 200 and put(call, PDF2)[0] == 200
        assert {S1, S2} & withheld(db, "manufacturing_restricted") == {S2}
        assert {S1, S2} & withheld(db, "manufacturing_reader") == set()
        reader = session(call, "manufacturing_reader")
        assert set(reads(call, S1, reader).values()) <= {200, 415} and set(reads(call, S2, reader).values()) <= {200, 415}


@pytest.mark.parametrize("value", ["true", "True", 1, 0, None, [True], {"a": 1}, "", 1.0])
def test_ur_a4_only_the_json_true_opens_and_a_wrong_type_adds_nothing(db, tmp_path, value):
    with serving(db, tmp_path) as call:
        assert _stage(call)[0] == 200
        _linked(call)
        status, out = call("POST", "/api/upload/add", {"dataset": D, "uploadId": sha256(PDF).hexdigest(), "openToRestricted": value})
        assert status == 400, out
        assert db.sql("SELECT count(*) FROM v2_uploaded_source;") == "0"


def test_ur_a4_false_is_closed(db, tmp_path):
    with serving(db, tmp_path) as call:
        assert put(call, PDF, openToRestricted=False)[0] == 200
        assert db.sql("SELECT open_to_restricted FROM v2_uploaded_source;") == "f"


def test_ur_a5_no_extra_right_for_a_reader(db, tmp_path):
    with serving(db, tmp_path) as call:
        assert _stage(call, PDF)[0] == 200
        for user in ("manufacturing_reader", "manufacturing_restricted", "finance_restricted", "finance_reader"):
            h = session(call, user)
            for body in ({"openToRestricted": True}, {"openToRestricted": "yes"}, {}):
                assert call("POST", "/api/upload/add", {"dataset": D, "uploadId": sha256(PDF).hexdigest(), **body}, h)[0] == 403
        assert db.sql("SELECT count(*) FROM v2_uploaded_source;") == "0"


def test_ur_a6_a_database_from_before_the_column(db, acc, tmp_path):
    db.sql("INSERT INTO v2_uploaded_source (dataset, sha256, source_id, title, mime, bytes, actor, state) "
           f"VALUES ('{D}', '{'b' * 64}', '{D}:source:local-{'b' * 64}', 't', 'application/pdf', 1, 'admin', 'ready');")
    db.sql("ALTER TABLE v2_uploaded_source DROP COLUMN open_to_restricted;")
    access.initialize_access(db)
    access.initialize_access(db)                                  # idempotent
    assert db.sql("SELECT open_to_restricted FROM v2_uploaded_source;") == "f"
    assert f"{D}:source:local-{'b' * 64}" in withheld(db, "manufacturing_restricted")
    with serving(db, tmp_path) as call:
        assert call("GET", "/api/workspace", None, session(call, "manufacturing_reader"))[0] == 200


def test_ur_a7_remove_and_add_again_without_the_field_is_closed(db, tmp_path):
    with serving(db, tmp_path) as call:
        assert put(call, PDF, openToRestricted=True)[0] == 200
        assert call("POST", "/api/upload/remove", {"dataset": D, "sourceId": S1, "confirm": True})[1] == {"sourceId": S1, "removed": True}
        assert put(call, PDF)[0] == 200
        assert S1 in withheld(db, "manufacturing_restricted")
        assert reads(call, S1, session(call, "manufacturing_restricted"))["chunks"] == 403


FINANCE = {"jade-adverse-media", "cleaned_audio", "jade_call", "cleaned_pdf_3", "cleaned_pdf_4", "cleaned_pdf_5"}
MFG = {"MFG-003", "MFG-007", *(f"MFG-ZH-0{n}" for n in range(1, 7))}


def test_ur_b1_new_database(db, acc):
    assert withheld(db, "finance_restricted") == {f"financial-services:source:{k}" for k in FINANCE}
    assert withheld(db, "manufacturing_restricted") == {f"manufacturing:source:{k}" for k in MFG}
    assert withheld(db, "finance_reader") == withheld(db, "manufacturing_reader") == set()


def test_ur_b2_old_rows_are_kept_and_missing_rows_added(db, acc):
    new = ["financial-services:source:cleaned_pdf_3", "manufacturing:source:MFG-ZH-06"]
    db.sql("DELETE FROM v2_demo_restrictions WHERE source_id IN ('%s', '%s');" % tuple(new))
    db.sql("INSERT INTO v2_demo_restrictions VALUES ('finance_restricted', 'financial-services:source:extra-kept');")
    db.sql("INSERT INTO v2_demo_sessions VALUES ('h1', 'finance_reader', now() + interval '1 hour');")
    users = db.sql("SELECT count(*) FROM v2_demo_users;")
    access.initialize_access(db)
    access.initialize_access(db)
    assert set(new) <= withheld(db, "finance_restricted") | withheld(db, "manufacturing_restricted")
    assert "financial-services:source:extra-kept" in withheld(db, "finance_restricted")
    assert withheld(db, "manufacturing_restricted") == {f"manufacturing:source:{k}" for k in MFG}
    assert db.sql("SELECT count(*) FROM v2_demo_users;") == users and db.sql("SELECT count(*) FROM v2_demo_sessions;") == "1"


@pytest.mark.parametrize("dataset,user,reader,keys", [
    ("financial-services", "finance_restricted", "finance_reader", ("cleaned_pdf_3", "cleaned_pdf_4", "cleaned_pdf_5")),
    ("manufacturing", "manufacturing_restricted", "manufacturing_reader", tuple(f"MFG-ZH-0{n}" for n in range(1, 7)))])
def test_ur_b3_b4_newly_withheld_sources(db, tmp_path, dataset, user, reader, keys):
    with serving(db, tmp_path) as call:
        restricted, plain = session(call, user), session(call, reader)
        for key in keys:
            q = urlencode({"dataset": dataset, "sourceId": f"{dataset}:source:{key}"})
            for p in ("chunks", "evidence-links", "original-info", "original-text", "mapped-evidence"):
                assert call("GET", f"/api/{p}?{q}", None, restricted)[0] == 403, (key, p)
            assert call("GET", f"/api/chunks?{q}", None, plain)[0] == 200
            assert call("GET", f"/api/original-info?{q}", None, plain)[0] != 403
            assert call("GET", f"/api/evidence-links?{q}", None, plain)[0] == 200


def test_the_add_reply_states_the_stored_choice(db, tmp_path):
    # security review: a second add keeps the stored choice, so the page must be told what is stored, not what was ticked
    with serving(db, tmp_path) as call:
        status, out = put(call, PDF)
        assert status == 200 and out["openToRestricted"] is False
        sha = sha256(PDF).hexdigest()
        status, out = call("POST", "/api/upload/add", {"dataset": D, "uploadId": sha, "openToRestricted": True})
        assert status == 200 and out["already"] is True and out["openToRestricted"] is False
        assert S1 in withheld(db, "manufacturing_restricted")
        assert call("POST", "/api/upload/remove", {"dataset": D, "sourceId": S1, "confirm": True})[0] == 200
        status, out = put(call, PDF, openToRestricted=True)
        assert status == 200 and out["openToRestricted"] is True
