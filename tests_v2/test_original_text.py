"""GET /api/original-text (plan 2026-11-28-v2-evidence-original-pane, Round 3, cases OP-C1 to OP-C5).

The text of a text original as JSON {text, truncated}: the NRIC mask for every account, the identifier mask for every
account that is not an admin, at most 200,000 characters. Synthetic values only."""
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread
from urllib.parse import urlencode

from semantic_pipeline_v2.originals import Original
from semantic_pipeline_v2.workspace import review_database
from semantic_pipeline_v2.workspace_server import create_server
from test_catalog_graph import DATASET, HIDDEN, pg_bin, session

ACCOUNT, NRIC = "SG-Sv-12345-6", "S1234567D"
TEXT = f"Account {ACCOUNT} belongs to the holder with NRIC {NRIC}.\n\n## 1. Parties\nThe holder, A Ltd.\n"
# source ids of the finance workspace; the originals the tests put in place replace the real ones
OPEN, PDF, AUDIO = (f"{DATASET}:source:{key}" for key in ("cleaned_pdf_1", "cleaned_pdf_2", "cleaned_audio"))


class Running:
    def __init__(self, database, tmp_path):
        self.server = create_server(0, database)
        self.tmp_path, self.cookie = tmp_path, ""

    def __enter__(self):
        self.worker = Thread(target=self.server.serve_forever)
        self.worker.start()
        _, _, headers = self.call("GET", "/", include_headers=True)
        self.cookie = "; ".join(v.split(";", 1)[0] for n, v in headers if n == "Set-Cookie")
        self.server.identifier_values = {"account": {ACCOUNT}, "customer": set(), "manager": set()}
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def call(self, method, path, body=None, headers=None, *, include_headers=False):
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            headers = {"Origin": f"http://127.0.0.1:{self.server.server_port}", "Content-Type": "application/json",
                       "Cookie": self.cookie, **(headers or {})}
            client.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = client.getresponse()
            data = response.read()
            if response.getheader("Content-Type", "").startswith("application/json"):
                data = json.loads(data)
            return (response.status, data, response.getheaders()) if include_headers else (response.status, data)
        finally:
            client.close()

    def put(self, source_id, name, data):
        (self.tmp_path / name).write_bytes(data)
        self.server.originals[source_id] = Original(self.tmp_path, Path(name), sha256(data).hexdigest(), len(data))

    def text(self, source_id, headers=None, dataset=DATASET):
        return self.call("GET", "/api/original-text?" + urlencode({"dataset": dataset, "sourceId": source_id}), headers=headers)


def test_masked_text_for_a_reader_and_an_admin(tmp_path):
    with review_database(tmp_path / "state", pg_bin()) as database, Running(database, tmp_path) as run:
        run.put(OPEN, "note.md", TEXT.encode())
        status, out = run.text(OPEN)                                                           # OP-C2: admin
        assert status == 200 and ACCOUNT in out["text"] and NRIC not in out["text"]
        status, out = run.text(OPEN, session(run.call, "finance_reader"))                      # OP-C1
        assert status == 200 and out["truncated"] is False
        assert ACCOUNT not in out["text"] and NRIC not in out["text"] and "## 1. Parties" in out["text"]
        restricted = session(run.call, "finance_restricted")                                   # OP-C3
        run.put(HIDDEN, "hidden.md", TEXT.encode())
        status, out = run.text(HIDDEN, restricted)
        assert status == 403 and "text" not in out and ACCOUNT not in json.dumps(out)
        assert run.text(OPEN, restricted, dataset="manufacturing")[0] == 403
        assert run.text(OPEN, session(run.call, "manufacturing_reader"))[0] == 403


def test_other_answers(tmp_path):                                                              # OP-C4
    with review_database(tmp_path / "state", pg_bin()) as database, Running(database, tmp_path) as run:
        run.put(PDF, "input.pdf", b"%PDF-1.4 synthetic")
        run.put(AUDIO, "call.m4a", b"audio")
        assert run.text(PDF)[0] == 415 and run.text(AUDIO)[0] == 415
        assert run.text(f"{DATASET}:source:no-such-source")[0] == 404
        run.server.originals[OPEN] = Original(tmp_path, Path("gone.md"), sha256(b"x").hexdigest(), 1)
        assert run.text(OPEN)[0] == 404                                                        # missing file
        (tmp_path / "gone.md").write_bytes(b"y")
        assert run.text(OPEN)[0] == 409                                                        # changed file
        assert run.call("GET", "/api/original-text?" + urlencode({"dataset": DATASET}))[0] == 400
        assert run.call("GET", f"/api/original-text?dataset={DATASET}&sourceId={OPEN}&x=1")[0] == 400
        quiet = run.call("GET", "/api/original-info?" + urlencode({"dataset": DATASET, "sourceId": OPEN}), headers={"Cookie": ""})
        assert run.text(OPEN, {"Cookie": ""})[0] == quiet[0] and quiet[0] in (401, 403)         # no session
        assert run.call("POST", "/api/original-text", {})[0] in (404, 405, 501)                # read-only route


def test_text_is_cut_at_200000_characters(tmp_path):                                           # OP-C5
    with review_database(tmp_path / "state", pg_bin()) as database, Running(database, tmp_path) as run:
        run.put(OPEN, "long.md", ("é" * 250000).encode())
        status, out = run.text(OPEN)
        assert status == 200 and out["truncated"] is True and out["text"] == "é" * 200000
        run.put(OPEN, "exact.md", b"a" * 200000)
        status, out = run.text(OPEN)
        assert out["truncated"] is False and len(out["text"]) == 200000
        run.put(OPEN, "bad.md", b"ok \xff\xfe end")
        assert run.text(OPEN)[1]["text"].startswith("ok ")                                     # errors are replaced


def test_a_value_across_the_cut_is_never_shown_in_part(tmp_path):
    # review round 3: the cut came before the mask, so a reader got the leading digits of a value that straddles it
    reader = None
    with review_database(tmp_path / "state", pg_bin()) as database, Running(database, tmp_path) as run:
        reader = session(run.call, "finance_reader")
        for value in (ACCOUNT, NRIC):
            head = "word " * 39999 + "x" * (5 - 3)          # the value starts 3 characters before the cut
            assert len(head) == 200000 - 3
            run.put(OPEN, "cut.md", (head + value + " tail").encode())
            status, out = run.text(OPEN, reader)
            assert status == 200 and out["truncated"] is True and len(out["text"]) <= 200000
            assert value[:3] not in out["text"][-12:], out["text"][-12:]
