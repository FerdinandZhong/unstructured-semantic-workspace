"""Upload join (plan 2026-11-25-v2-upload-contract): preview Pipeline A, then add exactly the preview. Fakes only."""

from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.parse import urlencode

import pytest

from semantic_pipeline_v2 import answer_path, uploads, workspace_server
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.ocr import MistralOcr
from semantic_pipeline_v2.workspace import review_database
from test_answer_plan import plan
from test_catalog_build import Chat, Embedder
from test_catalog_graph import pg_bin
from test_evidence_labeler import FixtureLabeler
from test_ocr import FakeMistral
from test_workspace import running_server

D = "manufacturing"
PDF = b"%PDF-1.7\nSynthetic upload"
U = sha256(PDF).hexdigest()
S = f"{D}:source:local-{U}"
NAME = "<img src=x onerror=1> it's :'dataset' ..合同.pdf"
PAGES = {"model": "test-ocr", "pages": [
    {"index": 0, "markdown": "The zephyrine gearbox carries a warranty of nineteen months from acceptance."},
    {"index": 1, "markdown": "## Delivery\n\n" + "The seller delivers the zephyrine gearbox to the Ningbo quay. " * 40}]}
TABLES = ("v2_uploaded_source", "v2_evidence_links")


class Interp:
    available, model = True, "scripted"

    def __init__(self, gate=None):
        self.calls, self.gate = 0, gate

    def complete(self, system, user):
        if self.gate:
            self.gate.wait(10)
        self.calls += 1
        if system == answer_path.PLAN_SYSTEM:
            return json.dumps(plan(evidence=[{"need": "warranty length of the zephyrine gearbox", "type": "text", "party": None,
                                              "required": True}], answer="text"))
        if system == answer_path.READ_SYSTEM:
            return json.dumps({"found": [{"need": 1, "clause": 1, "value": "nineteen months"}], "supporting": [], "summary": ""})
        return json.dumps({"interpretation": "A fake reading.", "links": []})


@pytest.fixture
def db(tmp_path):
    with review_database(tmp_path / "state", pg_bin()) as database:
        yield database


def session(call, user):
    _, _, headers = call("POST", "/api/session", {"userId": user, "recover": True}, {"Cookie": ""}, include_headers=True)
    return {"Cookie": "; ".join(v.split(";", 1)[0] for n, v in headers if n == "Set-Cookie")}


def serving(db, tmp_path, interp=None):
    return running_server(db, evidence_dir=tmp_path / "evidence", ocr=MistralOcr("fixture", opener=FakeMistral(PAGES)),
                          evidence_labeler=FixtureLabeler(lambda a, d: {"labels": []}), chunk_embedder=Embedder(),
                          mapping_embedder=None, interpreter=Interpreter(interp or Interp()), catalog_chat=Chat())


def stage(call, payload=PDF, name=NAME, mime="application/pdf", headers=None):
    return call("POST", "/api/ocr", {"dataset": D, "file": {
        "name": name, "mimeType": mime, "base64": b64encode(payload).decode()}}, headers)


def view(call, headers=None, upload=U):
    return call("GET", "/api/upload?" + urlencode({"dataset": D, "id": upload}), None, headers)


def linked(call, again=False):
    status, out = call("POST", "/api/upload/link", {"dataset": D, "uploadId": U, **({"again": True} if again else {})})
    assert status == 202, out
    for _ in range(200):
        status, out = view(call)
        assert status == 200
        if out["state"] in ("linked", "failed", "added"):
            return out
        time.sleep(.05)
    raise AssertionError(out)


def add(call, headers=None):
    return call("POST", "/api/upload/add", {"dataset": D, "uploadId": U}, headers)


def links(call, headers=None):
    return call("GET", "/api/evidence-links?" + urlencode({"dataset": D, "sourceId": S}), None, headers)


def chunks(call, headers=None):
    return call("GET", "/api/chunks?" + urlencode({"dataset": D, "sourceId": S}), None, headers)


def listed(call, headers=None):
    data = call("GET", "/api/workspace", None, headers)[1]["datasets"]
    return [s for d in data for s in d["sources"] if s["id"] == S]


def original(call, headers=None):
    return call("GET", "/api/original?" + urlencode({"dataset": D, "sourceId": S}), None, headers)


def nothing(call, db, tmp_path):
    assert listed(call) == [] and chunks(call)[1]["chunks"] == [] and links(call)[1]["links"] == []
    assert all(db.sql(f"SELECT count(*) FROM {t};") == "0" for t in TABLES)
    assert not [p for p in (tmp_path / "evidence").rglob("*.pdf")]
    assert call("GET", "/api/mapped-evidence?" + urlencode({"dataset": D, "sourceId": S}))[0] == 404


def saved(call):
    status, out = stage(call)
    assert status == 200 and out["uploadId"] == U
    assert linked(call)["state"] == "linked"
    status, out = add(call)
    assert status == 200, out
    return out


def test_preview_writes_nothing_and_add_saves_exactly_the_preview(db, tmp_path):
    interp = Interp()
    with serving(db, tmp_path, interp) as call:
        assert stage(call)[0] == 200
        status, out = view(call)
        assert (status, out["state"], out["links"], out["source"]["title"]) == (200, "staged", [], NAME)
        assert out["source"]["id"] == S and out["source"]["sha256"] == U
        assert add(call)[0] == 409
        out = linked(call)
        assert out["state"] == "linked" and out["done"] == out["total"] >= 2 and out["degraded"] == 0
        assert {p["page"] for p in out["passages"]} >= {0, 1}
        nothing(call, db, tmp_path)
        calls = interp.calls
        assert linked(call)["state"] == "linked" and interp.calls == calls     # a second call starts no run
        linked(call, again=True)
        assert interp.calls > calls
        before, calls = view(call)[1], interp.calls
        status, done = add(call)
        assert status == 200 and done == {"sourceId": S, "passages": len(before["passages"]),
                                          "links": len(before["links"]), "already": False, "openToRestricted": False}
        assert interp.calls == calls                                            # no second model run
        drop = lambda rows: [{k: v for k, v in r.items() if k != "recorded_at"} for r in rows]
        status, after = links(call)
        assert status == 200 and drop(after["links"]) == drop(before["links"])
        assert all(set(a) == set(b) for a, b in zip(before["links"], after["links"]))
        assert all(k["status"] == "proposed" for k in after["links"])
        assert [(c["chunk_id"], c["page"], c["text"]) for c in chunks(call)[1]["chunks"]] == [
            (p["chunkId"], p["page"], p["text"]) for p in before["passages"]]
        assert view(call)[1]["state"] == "added"
        assert call("GET", "/api/uploads?" + urlencode({"dataset": D}))[1] == {
            "uploads": [{"uploadId": U, "title": NAME, "state": "added"}]}


def test_added_source_is_ordinary_and_survives_a_restart(db, tmp_path):
    workspace_server.import_models(db, say=lambda m: None)
    for turn in range(2):
        with serving(db, tmp_path) as call:
            if not turn:
                saved(call)
            record, = listed(call)
            assert record["title"] == NAME and record["uploaded"] is True
            status, body, headers = call("GET", "/api/original?" + urlencode({"dataset": D, "sourceId": S}), include_headers=True)
            assert status == 200 and body == PDF and dict(headers)["Content-Type"] == "application/pdf"
            info = call("GET", "/api/original-info?" + urlencode({"dataset": D, "sourceId": S}))[1]
            assert info["filename"] == NAME and info["canPreview"]
            evidence = call("GET", "/api/mapped-evidence?" + urlencode({"dataset": D, "sourceId": S}))[1]["evidence"]
            assert evidence["observations"]
            rows = links(call)[1]["links"]
            assert rows
            status, out = call("POST", "/api/catalog-correction", {
                "dataset": D, "kind": "evidence_link", "chunkId": rows[0]["chunk_id"],
                "definitionId": rows[0]["definition_id"], "patch": {"status": "corrected"}})
            assert status == 200, out
            assert links(call)[1]["links"][0]["status"] == "corrected"
            status, preview = call("POST", "/api/catalog/build/preview", {"dataset": D})
            assert status == 200, preview
    # reprocessing through the prepared-source path reads the same source
    with serving(db, tmp_path) as call:
        status, out = call("POST", "/api/ocr", {"dataset": D, "sourceId": S, "options": {}})
        assert status == 200 and out["evidenceStatus"] == "saved" and out["evidenceLinks"]["status"] == "saved"
        assert len(listed(call)) == 1


def test_ask_finds_the_passage_and_the_catalog_build_reads_it(db, tmp_path, monkeypatch):
    from semantic_pipeline_v2 import concept_catalog
    seen = []
    monkeypatch.setattr(concept_catalog, "build_from_links", lambda dataset, rows, *a, **k: seen.extend(rows) or {
        "version": "cat-x", "stats": {}, "concepts": []})
    question = {"dataset": D, "question": "How long is the warranty of the zephyrine gearbox?"}
    with serving(db, tmp_path) as call:
        stage(call)
        linked(call)
        assert "nineteen" not in str(call("POST", "/api/answer", question)[1])        # not before add
        add(call)
        assert call("POST", "/api/catalog/build/preview", {"dataset": D})[0] == 200
        assert any(r["source"] == S for r in seen)
        status, out = call("POST", "/api/answer", question)
        assert status == 200 and out["status"] == "answered", out
        assert out["conclusion"] == "nineteen months" and any(S in json.dumps(c) for c in out["citations"])
        restricted = session(call, "manufacturing_restricted")
        assert "nineteen" not in str(call("POST", "/api/answer", question, restricted)[1])


def test_access(db, tmp_path):
    with serving(db, tmp_path) as call:
        reader, restricted, finance = (session(call, u) for u in ("manufacturing_reader", "manufacturing_restricted", "finance_reader"))
        other = session(call, "admin")
        for h in (reader, restricted, finance):
            assert stage(call, headers=h)[0] == 403
        assert stage(call)[0] == 200
        for h in (reader, restricted, finance):
            assert view(call, h)[0] == 403 and add(call, h)[0] == 403
            assert call("POST", "/api/upload/link", {"dataset": D, "uploadId": U}, h)[0] == 403
            assert call("GET", "/api/uploads?" + urlencode({"dataset": D}), None, h)[0] == 403
        assert view(call, other)[0] == 404 and add(call, other)[0] == 404
        assert call("GET", "/api/uploads?" + urlencode({"dataset": D}), None, other)[1] == {"uploads": []}
        assert call("POST", "/api/upload/add", {"dataset": D, "uploadId": U}, {"Origin": "http://evil.example"})[0] == 403
        assert view(call, upload="nope")[0] == 404
        db.sql("INSERT INTO v2_demo_restrictions VALUES ('admin', 'manufacturing:source:manufacturing-model');")
        assert call("POST", "/api/upload/link", {"dataset": D, "uploadId": U})[0] == 403
        db.sql("DELETE FROM v2_demo_restrictions WHERE user_id = 'admin';")
        linked(call)
        assert add(call)[0] == 200
        assert len(listed(call, reader)) == 1 and links(call, reader)[1]["links"]
        # fail closed: no restriction row names the upload, and the restricted account still reads nothing of it
        assert listed(call, restricted) == []
        for read in (links, chunks, original):
            assert read(call, restricted)[0] == 403
        export = call("GET", "/api/evidence-links/export?" + urlencode({"dataset": D}), None, restricted)[1]
        assert "zephyrine" not in str(export) and "zephyrine" not in json.dumps(call("GET", "/api/workspace", None, restricted)[1])
        assert "nineteen" not in json.dumps(call("POST", "/api/answer", {
            "dataset": D, "question": "What does the document state about acceptance?"}, restricted)[1])
        # an existing reader that gains any restriction is withheld too
        db.sql("INSERT INTO v2_demo_restrictions VALUES ('manufacturing_reader', 'manufacturing:source:MFG-003');")
        assert links(call, reader)[0] == 403
        for h in (reader, restricted, finance):
            assert call("POST", "/api/upload/remove", {"dataset": D, "sourceId": S, "confirm": True}, h)[0] == 403


@pytest.mark.parametrize("name,mime,payload,expected", [
    ("a.pdf", "application/pdf", b"not a pdf", 415), ("a.svg", "image/svg+xml", b"<svg/>", 415),
    ("../a.pdf", "application/pdf", PDF, 400), ("a\x00.pdf", "application/pdf", PDF, 400),
    ("a\ud800.pdf", "application/pdf", PDF, 400), ("x.pdf", "application/pdf", PDF + b"/XFA ", 415)])
def test_bad_files_are_refused_and_not_staged(db, tmp_path, name, mime, payload, expected):
    with serving(db, tmp_path) as call:
        assert stage(call, payload, name, mime)[0] == expected
        assert call("GET", "/api/uploads?" + urlencode({"dataset": D}))[1] == {"uploads": []}


@pytest.mark.parametrize("target", ["evidence.save", "chunk_index.write", "evidence_links.replace", "ready"])
def test_a_failed_add_leaves_nothing_and_retry_works(db, tmp_path, monkeypatch, caplog, target):
    from semantic_pipeline_v2.chunk_index import ChunkIndex
    from semantic_pipeline_v2.evidence_links import EvidenceLinks
    from semantic_pipeline_v2.mapped_evidence import MappedEvidence
    owner, attr = {"evidence.save": (MappedEvidence, "save"), "chunk_index.write": (ChunkIndex, "write"),
                   "evidence_links.replace": (EvidenceLinks, "replace"), "ready": (uploads, "set_ready")}[target]
    real = getattr(owner, attr)

    def broken(*a, **k):
        if target != "ready":
            real(*a, **k)            # the write itself lands, then the process meets an error
        raise RuntimeError("disk")

    with serving(db, tmp_path) as call:
        assert stage(call)[0] == 200
        linked(call)
        monkeypatch.setattr(owner, attr, broken)
        status, out = add(call)
        assert status == 500 and "Nothing was saved" in out["error"]
        assert "RuntimeError: disk" in caplog.text     # the server log keeps the cause (a public FDA 483 showed only the type)
        nothing(call, db, tmp_path)
        assert view(call)[1]["state"] == "linked"
        monkeypatch.setattr(owner, attr, real)
        assert add(call)[0] == 200 and len(listed(call)) == 1


def test_an_interrupted_add_is_purged_at_start(db, tmp_path, monkeypatch):
    with serving(db, tmp_path) as call:
        saved(call)
    db.sql("UPDATE v2_uploaded_source SET state = 'adding';")          # the process died before the last step
    with serving(db, tmp_path) as call:
        nothing(call, db, tmp_path)
        assert saved(call)["already"] is False


def test_failed_link_run_is_reported_and_reruns(db, tmp_path, monkeypatch):
    real = uploads.build_links
    with serving(db, tmp_path) as call:
        assert stage(call)[0] == 200
        monkeypatch.setattr(uploads, "build_links", lambda *a, **k: (_ for _ in ()).throw(ValueError("secret detail")))
        out = linked(call)
        assert out["state"] == "failed" and "secret" not in out["error"] and add(call)[0] == 409
        monkeypatch.setattr(uploads, "build_links", real)
        assert linked(call, again=True)["state"] == "linked"


def test_same_bytes_again_make_no_second_source(db, tmp_path):
    with serving(db, tmp_path) as call:
        first = saved(call)
        rows, pieces = links(call)[1]["links"], chunks(call)[1]["chunks"]
        assert add(call)[1] == {**first, "already": True}
        assert saved(call)["already"] is True                         # staged, linked and added again
        assert links(call)[1]["links"] == rows and chunks(call)[1]["chunks"] == pieces and len(listed(call)) == 1
    with serving(db, tmp_path) as call:
        assert saved(call)["already"] is True and len(listed(call)) == 1


def test_the_newest_eight_are_held(db, tmp_path):
    with serving(db, tmp_path) as call:
        for n in range(9):
            assert stage(call, PDF + bytes([65 + n]), f"f{n}.pdf")[0] == 200
        held = call("GET", "/api/uploads?" + urlencode({"dataset": D}))[1]["uploads"]
        assert len(held) == 8 and "f0.pdf" not in {u["title"] for u in held}


def remove(call, **extra):
    return call("POST", "/api/upload/remove", {"dataset": D, "sourceId": S, "confirm": True, **extra})


def test_remove(db, tmp_path):
    with serving(db, tmp_path) as call:
        saved(call)
        assert remove(call, confirm=False)[0] == 400
        assert remove(call, sourceId="manufacturing:source:MFG-003")[0] == 404
        db.sql(f"INSERT INTO v2_release (dataset, version, content_sha256, model_sha256, counts, source_ids, principal_id, document) "
               f"VALUES ('{D}', 1, 'x', 'x', '{{}}', '[\"{S}\"]', 'admin', 'x');")
        status, out = remove(call)
        assert status == 409 and "release" in out["error"]
        db.sql("DELETE FROM v2_release;")
        row = links(call)[1]["links"][0]
        call("POST", "/api/catalog-correction", {"dataset": D, "kind": "evidence_link", "chunkId": row["chunk_id"],
                                                 "definitionId": row["definition_id"], "patch": {"status": "corrected"}})
        for version, chunk in (("cat-old", "other"), ("cat-new", row["chunk_id"])):
            db.sql("INSERT INTO v2_catalog_concept (concept_id, dataset, catalog_version, label, origin, record) VALUES "
                   f"('c', '{D}', '{version}', 'L', 'document', '{{\"evidence\": {{\"chunks\": [\"{chunk}\"]}}}}');")
        assert remove(call) == (200, {"sourceId": S, "removed": True})
        nothing(call, db, tmp_path)
        assert db.sql("SELECT catalog_version FROM v2_catalog_concept;") == "cat-old"
        assert db.sql("SELECT count(*) FROM v2_catalog_correction;") == "0"
        assert remove(call)[0] == 404
        assert saved(call)["already"] is False and links(call)[1]["links"][0]["status"] == "proposed"


# ---- AU (plan 2026-11-28-v2-ask-reliability-audio-upload): an audio file added in the browser is transcribed by the
# transcription path of dataset audio, staged like an OCR result, and follows the upload flow unchanged.

MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 8
M4A = b"\x00\x00\x00\x1cftypM4A \x00\x00\x00\x00M4A mp42isom" + b"\x00\x00\x00\x08free"


def box(major, *compatible):
    """An ISO media file head: the ftyp box names the major brand and the compatible brands."""
    brands = major + b"\x00\x00\x02\x00" + b"".join(compatible)
    return (8 + len(brands)).to_bytes(4, "big") + b"ftyp" + brands + b"\x00\x00\x00\x08free"
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 16
OGG = b"OggS\x00\x02" + b"\x00" * 20
A = sha256(MP3).hexdigest()
SA = f"{D}:source:local-{A}"
TURNS = [("speaker_1", "Buyer turn. The zephyrine gearbox carries a warranty of nineteen months from acceptance. " * 3),
         ("speaker_1", "Buyer turn again. We expect delivery at the Ningbo quay within the agreed window. " * 3),
         ("speaker_2", "Seller turn. Delivery to the Ningbo quay is confirmed for the zephyrine gearbox order. " * 3),
         ("speaker_2", "Seller turn again. The order ships in two crates with the inspection papers enclosed. " * 3),
         ("speaker_1", "Buyer closing turn. Thank you, the warranty and delivery terms are clear to us now. " * 3)]
CALL = {"model": "voxtral-test", "language": "en", "segments": [
    {"text": text, "start": float(n), "end": n + 1.0, "speaker_id": who} for n, (who, text) in enumerate(TURNS)]}


def hearing(db, tmp_path, reply=CALL, interp=None):
    from test_transcribe import FakeMistral as FakeAudio
    from semantic_pipeline_v2.transcribe import MistralTranscribe
    audio = FakeAudio(reply)
    server = running_server(db, evidence_dir=tmp_path / "evidence", ocr=MistralOcr("fixture", opener=FakeMistral(PAGES)),
                            transcriber=MistralTranscribe("fixture", opener=audio),
                            evidence_labeler=FixtureLabeler(lambda a, d: {"labels": []}), chunk_embedder=Embedder(),
                            mapping_embedder=None, interpreter=Interpreter(interp or Interp()), catalog_chat=Chat())
    return server, audio


@pytest.mark.parametrize("name,mime,payload,sent", [
    ("call.mp3", "audio/mpeg", MP3, "audio/mpeg"), ("call.m4a", "audio/mp4", M4A, "audio/mp4"),
    ("call.M4A", "audio/x-m4a", M4A, "audio/mp4"), ("call.wav", "audio/wav", WAV, "audio/wav"),
    ("call.wav", "audio/x-wav", WAV, "audio/wav"), ("call.ogg", "audio/ogg", OGG, "audio/ogg"),
    # a phone call recorder writes a generic ISO brand for an audio-only .m4a (controller, 28 November)
    ("phone call.m4a", "audio/mp4", box(b"isom", b"isom", b"iso2", b"mp41"), "audio/mp4"),
    ("phone call.m4a", "audio/mp4", box(b"mp42", b"isom", b"mp42"), "audio/mp4")])
def test_au_a1_each_accepted_audio_type_is_transcribed_once_and_staged(db, tmp_path, name, mime, payload, sent):
    server, audio = hearing(db, tmp_path)
    with server as call:
        status, out = stage(call, payload, name, mime)
        assert status == 200, out
        assert len(audio.requests) == 1 and f"Content-Type: {sent}".encode() in audio.requests[0][2]
        assert out["uploadId"] == sha256(payload).hexdigest() and out["source"]["mimeType"] == sent
        assert out["pages"][0]["markdown"].startswith("Buyer turn.") and out["evidenceStatus"] == "ephemeral"
        assert {o["citation"]["kind"] for o in out["evidence"]["observations"]} == {"transcript"}
        assert call("GET", "/api/uploads?" + urlencode({"dataset": D}))[1]["uploads"] == [
            {"uploadId": sha256(payload).hexdigest(), "title": name, "state": "staged"}]


def test_au_a1_uploaded_audio_is_cut_by_turn_linked_added_and_cited(db, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_TURN_PASSAGES", "1")
    from semantic_pipeline_v2 import concept_catalog
    monkeypatch.setattr(concept_catalog, "build_from_links", lambda *a, **k: {"version": "cat-x", "stats": {}, "concepts": []})
    question = {"dataset": D, "question": "How long is the warranty of the zephyrine gearbox?"}
    interp = Interp()
    server, audio = hearing(db, tmp_path, interp=interp)
    with server as call:
        assert stage(call, MP3, "supplier call.mp3", "audio/mpeg")[0] == 200
        status, out = call("POST", "/api/upload/link", {"dataset": D, "uploadId": A})
        assert status == 202, out
        for _ in range(200):
            out = view(call, upload=A)[1]
            if out["state"] != "running":
                break
            time.sleep(.05)
        assert out["state"] == "linked", out
        texts = [p["text"] for p in out["passages"]]
        # cut at speaker turns: a passage holds whole turns (a cut by length starts one at "Seller turn again")
        assert len(texts) == 2 and texts[0].startswith("Buyer turn.") and "Seller" not in texts[0], texts
        assert texts[1].startswith("Seller turn.") and texts[1].rstrip().endswith("clear to us now."), texts
        status, done = call("POST", "/api/upload/add", {"dataset": D, "uploadId": A})
        assert status == 200 and done["sourceId"] == SA and done["passages"] == len(texts), done
        record, = [s for d in call("GET", "/api/workspace")[1]["datasets"] for s in d["sources"] if s["id"] == SA]
        assert record["kind"] == "audio" and record["uploaded"] is True and record["title"] == "supplier call.mp3"
        status, body, headers = call("GET", "/api/original?" + urlencode({"dataset": D, "sourceId": SA}), include_headers=True)
        assert status == 200 and body == MP3 and dict(headers)["Content-Type"] == "audio/mpeg"
        stored = call("GET", "/api/chunks?" + urlencode({"dataset": D, "sourceId": SA}))[1]["chunks"]
        assert [c["text"] for c in stored] == texts
        cites = call("GET", "/api/mapped-evidence?" + urlencode({"dataset": D, "sourceId": SA}))[1]["evidence"]["observations"]
        assert cites and {c["citation"]["kind"] for c in cites} == {"transcript"}
        assert call("GET", "/api/evidence-links?" + urlencode({"dataset": D, "sourceId": SA}))[1]["links"]
        status, answer = call("POST", "/api/answer", question)
        assert status == 200 and answer["status"] == "answered", answer
        assert any(SA in json.dumps(c) for c in answer["citations"])
        assert len(audio.requests) == 1                     # one transcription call for the file, no other new call


@pytest.mark.parametrize("name,mime,payload,expected", [
    ("clip.mp4", "video/mp4", M4A, 415), ("clip.mov", "video/quicktime", M4A, 415),
    ("a.flac", "audio/flac", b"fLaC" + b"\x00" * 30, 415), ("a.webm", "audio/webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 30, 415),
    ("a.mp3", "audio/mpeg", PDF, 415), ("a.wav", "audio/wav", MP3, 415), ("a.m4a", "audio/mp4", WAV, 415),
    ("a.ogg", "audio/ogg", b"\xff\xd8\xff" + b"\x00" * 30, 415), ("a.mp3", "application/pdf", MP3, 415),
    ("a.mp3", "audio/mpeg", b"ID3" + b"\x00" * (12 * 1024 * 1024), 413),
    # review M2 (28 November): a QuickTime movie, an image or text renamed as audio is refused by its content
    # (an MP4 video with a generic ISO brand passes, by decision: the provider transcribes its audio track or refuses)
    ("clip.m4a", "audio/mp4", box(b"qt  ", b"qt  "), 415),                                     # MOV
    ("photo.m4a", "audio/mp4", box(b"heic", b"mif1", b"heic"), 415),                           # HEIC
    ("photo.m4a", "audio/mp4", box(b"mif1", b"mif1", b"heix"), 415),                           # HEIF image
    ("phone.m4a", "audio/mp4", box(b"3gp4", b"isom", b"3gp4"), 415),                           # 3GP
    ("notes.mp3", "audio/mpeg", "\ufeff<html><script>alert(1)</script>".encode("utf-16-le"), 415),   # UTF-16 text
    ("notes.mp3", "audio/mpeg", b"\xff\xfe" + "Hello, world".encode("utf-16-le"), 415),         # UTF-16 text
    ("song.mp3", "audio/mpeg", b"\xff\xf1\x50\x80\x02\x1f\xfc" + b"\x00" * 30, 415),           # AAC ADTS
    ("page.mp3", "audio/mpeg", b"ID3<html><script>alert(1)</script></html>", 415)])              # polyglot
def test_au_a2_unsupported_oversized_or_not_audio_is_refused_before_the_provider(db, tmp_path, name, mime, payload, expected):
    server, audio = hearing(db, tmp_path)
    with server as call:
        status, out = stage(call, payload, name, mime)
        assert status == expected, out
        assert not audio.requests and call("GET", "/api/uploads?" + urlencode({"dataset": D}))[1] == {"uploads": []}
        chinese = (Path(__file__).resolve().parents[1] / "docs/design/v2-workspace/i18n/zh-CN.server.js").read_text()
        assert json.dumps(out["error"]) + ": " in chinese, out          # the refusal reads in both languages


def test_au_a2_an_oversized_request_names_no_ocr_and_reads_in_chinese(db, tmp_path, monkeypatch):
    """Review M3: a request over the bound is refused before its body is read; for audio the text must not say OCR.
    The bound is lowered so the test client is not cut off while it still sends a 16 MiB body."""
    monkeypatch.setattr(workspace_server, "MAX_REQUEST", 512)
    server, audio = hearing(db, tmp_path)
    with server as call:
        status, out = stage(call, MP3 * 8, "long.mp3", "audio/mpeg")
        assert status == 413 and "OCR" not in out["error"] and "12 MiB" in out["error"], out
        chinese = (Path(__file__).resolve().parents[1] / "docs/design/v2-workspace/i18n/zh-CN.server.js").read_text()
        assert json.dumps(out["error"]) + ": " in chinese and not audio.requests


def test_au_a3_a_provider_400_says_the_file_could_not_be_transcribed_not_try_again(db, tmp_path):
    from urllib.error import HTTPError
    server, audio = hearing(db, tmp_path, reply=HTTPError("u", 400, "private provider detail", {}, None))
    with server as call:
        status, out = stage(call, MP3, "call.mp3", "audio/mpeg")
        assert (status, out["error"]) == (502, "Mistral could not transcribe this audio."), out
        assert call("GET", "/api/uploads?" + urlencode({"dataset": D}))[1] == {"uploads": []}


def test_m5_audio_uploads_keep_the_access_rules(db, tmp_path):
    """Review M5: a reader, a restricted or another dataset's account cannot transcribe audio (no provider call); another
    admin cannot read this session's staged audio; after add, the restricted account reads nothing of it."""
    server, audio = hearing(db, tmp_path)
    with server as call:
        reader, restricted, finance = (session(call, u) for u in ("manufacturing_reader", "manufacturing_restricted", "finance_reader"))
        other = session(call, "admin")
        for h in (reader, restricted, finance):
            assert stage(call, MP3, "call.mp3", "audio/mpeg", headers=h)[0] == 403
        assert not audio.requests
        assert stage(call, MP3, "call.mp3", "audio/mpeg")[0] == 200 and len(audio.requests) == 1
        assert view(call, other, upload=A)[0] == 404
        assert call("POST", "/api/upload/add", {"dataset": D, "uploadId": A}, other)[0] == 404
        for h in (reader, restricted, finance):
            assert view(call, h, upload=A)[0] == 403
        status, out = call("POST", "/api/upload/link", {"dataset": D, "uploadId": A})
        for _ in range(200):
            if view(call, upload=A)[1]["state"] != "running":
                break
            time.sleep(.05)
        assert call("POST", "/api/upload/add", {"dataset": D, "uploadId": A})[0] == 200
        for read in ("/api/chunks", "/api/evidence-links", "/api/original"):
            assert call("GET", read + "?" + urlencode({"dataset": D, "sourceId": SA}), None, restricted)[0] == 403, read
        assert "zephyrine" not in json.dumps(call("GET", "/api/workspace", None, restricted)[1])


def test_au_a3_provider_failure_says_try_again_keeps_nothing_and_a_retry_works(db, tmp_path):
    from urllib.error import HTTPError
    server, audio = hearing(db, tmp_path, reply=HTTPError("u", 503, "private provider detail", {}, None))
    with server as call:
        status, out = stage(call, MP3, "call.mp3", "audio/mpeg")
        assert (status, out["error"]) == (502, "Mistral transcription had a temporary problem. Try again."), out
        assert "private" not in json.dumps(out)
        assert call("GET", "/api/uploads?" + urlencode({"dataset": D}))[1] == {"uploads": []}
        audio.result = CALL
        status, out = stage(call, MP3, "call.mp3", "audio/mpeg")
        assert status == 200 and out["uploadId"] == A and len(audio.requests) == 2


def test_au_a2_no_transcription_connector_is_a_clear_refusal(db, tmp_path):
    from semantic_pipeline_v2.transcribe import MistralTranscribe
    with running_server(db, evidence_dir=tmp_path / "evidence", ocr=MistralOcr("fixture", opener=FakeMistral(PAGES)),
                        transcriber=MistralTranscribe(""), evidence_labeler=FixtureLabeler(lambda a, d: {"labels": []}),
                        chunk_embedder=Embedder(), mapping_embedder=None, interpreter=Interpreter(Interp())) as call:
        status, out = stage(call, MP3, "call.mp3", "audio/mpeg")
        assert status == 503 and "MISTRAL_API_KEY" in out["error"]
        chinese = (Path(__file__).resolve().parents[1] / "docs/design/v2-workspace/i18n/zh-CN.server.js").read_text()
        assert json.dumps(out["error"]) + ": " in chinese


def test_au_a4_a_pdf_upload_still_goes_to_ocr_and_stays_a_pdf_source(db, tmp_path):
    server, audio = hearing(db, tmp_path)
    with server as call:
        saved(call)
        record, = listed(call)
        assert record["kind"] == "pdf" and not audio.requests


def test_no_upload_changes_nothing(db, tmp_path):
    from semantic_pipeline_v2.workspace import DATASETS, load_workspace
    with serving(db, tmp_path) as call:
        got = {d["id"]: [s["id"] for s in d["sources"]] for d in call("GET", "/api/workspace")[1]["datasets"]}
        assert got == {k: [s["id"] for s in load_workspace(k)["sources"]] for k in DATASETS}
