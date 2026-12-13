"""Uploaded files: preview Pipeline A on a staged file, then add exactly the preview as a source of the dataset.

Contract: docs/plans/2026-11-25-v2-upload-contract.md. Staging is in memory and per session. Add writes the registry row as
`adding`, then the file, the evidence, the chunks and the links, then sets it `ready`. A failure purges all of it, and a
row that is not `ready` is purged at the next start, so no half source remains. Remove is the same purge."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit

from ._pilot_postgres import PilotDatabaseError
from .ask_trace import Progress
from .chunk_index import units_from_observations, units_from_pages, visible as chunk_visible
from .definition_cards import load_cards
from .evidence_links import RECORD_FIELDS, build_links
from .extracted_fields import mask_extracted
from .link_measures import identity_keys
from .ocr import OcrError
from .originals import Original
from .path1 import Path1Mapper
from .physical_mapping import merge_links, template_links
from .semantic_store import _lit

log = logging.getLogger(__name__)
HELD = 8
MAX_BODY = 4096
SUFFIX = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg",
          "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/wav": ".wav", "audio/ogg": ".ogg"}
DDL = """CREATE TABLE IF NOT EXISTS v2_uploaded_source (
    dataset text NOT NULL, sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'), source_id text PRIMARY KEY,
    title text NOT NULL, mime text NOT NULL, bytes bigint NOT NULL, actor text NOT NULL,
    state text NOT NULL CHECK (state IN ('adding', 'ready', 'removing')), added_at timestamptz NOT NULL DEFAULT now(),
    open_to_restricted boolean NOT NULL DEFAULT false);
ALTER TABLE v2_uploaded_source ADD COLUMN IF NOT EXISTS open_to_restricted boolean NOT NULL DEFAULT false;"""


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Staged:
    def __init__(self, dataset, owner, result, payload, mapped):
        source = result["source"]
        self.dataset, self.owner, self.payload, self.mapped = dataset, owner, payload, mapped
        self.title, self.mime, self.sha = source["filename"], source["mimeType"], source["sha256"]
        self.source_id = f"{dataset}:source:local-{self.sha}"
        self.pages = result["pages"]
        self.state, self.done, self.total, self.error, self.opened = "staged", 0, 0, None, None
        self.rows, self.text, self.links = [], "", []

    def progress(self, done, total):
        self.done, self.total = done, total


class Stage:
    """ponytail: in server memory, newest 8 over all sessions; a restart forgets staged files."""

    def __init__(self):
        self.lock, self.items = Lock(), {}

    def put(self, item):
        with self.lock:
            self.items.pop((item.owner, item.sha), None)
            self.items[item.owner, item.sha] = item
            for key in list(self.items)[:-HELD]:
                del self.items[key]

    def get(self, owner, sha):
        with self.lock:
            return self.items.get((owner, sha))

    def of(self, owner):
        with self.lock:
            return [i for i in self.items.values() if i.owner == owner]


# ---------------------------------------------------------------- registry

def record_of(item):
    kind = "pdf" if item["mime"] == "application/pdf" else "audio" if item["mime"].startswith("audio/") else "image"
    return {"id": item["source_id"], "title": item["title"], "kind": kind,
            "description": "File added by an admin of this dataset.", "uploaded": True, "examples": []}


def _folder(server, dataset):
    return Path(server.uploads_dir) / dataset


def _rows(server, where="TRUE"):
    return json.loads(server.review_store.sql(
        f"SELECT COALESCE(jsonb_agg(to_jsonb(u) ORDER BY added_at, source_id), '[]'::jsonb) FROM v2_uploaded_source u WHERE {where};"))


def _row(server, source_id):
    return next(iter(_rows(server, f"source_id = {_lit(source_id)}")), None)


def _pin(server, row):
    server.source_pins[row["source_id"]] = row["sha256"]
    server.evidence.source_pins[row["source_id"]] = row["sha256"]


def _register(server, row):
    """Make a ready upload an ordinary source. A new list: other threads iterate the old one."""
    _pin(server, row)
    server.originals[row["source_id"]] = Original(
        _folder(server, row["dataset"]), Path(row["sha256"] + SUFFIX[row["mime"]]), row["sha256"], row["bytes"], row["title"])
    workspace = server.workspaces[row["dataset"]]
    workspace["sources"] = [*(s for s in workspace["sources"] if s["id"] != row["source_id"]), record_of(row)]


def set_ready(server, source_id):
    server.review_store.sql(f"UPDATE v2_uploaded_source SET state = 'ready' WHERE source_id = {_lit(source_id)};")


def _purge(server, row):
    """Delete a source and all that was derived from it. The registry row goes last, in one transaction with the
    database rows, so a crash before it leaves a row that the next start purges again."""
    dataset, sid = row["dataset"], row["source_id"]
    workspace = server.workspaces[dataset]
    workspace["sources"] = [s for s in workspace["sources"] if s["id"] != sid]
    server.originals.pop(sid, None)
    chunks = {c["chunk_id"] for c in server.chunk_index.read(dataset, sid)} | {
        k["chunk_id"] for k in server.evidence_links.read(dataset, sid)}
    server.chunk_index.remove(sid)
    server.evidence.remove(sid)
    for suffix in (SUFFIX[row["mime"]], ".part"):
        (_folder(server, dataset) / (row["sha256"] + suffix)).unlink(missing_ok=True)
    d, s = _lit(dataset), _lit(sid)
    named = f"ARRAY[{', '.join(map(_lit, sorted(chunks)))}]::text[]"
    # a catalog version that cites the file was derived from it; the last version without it is current again
    server.review_store.sql(f"""BEGIN;
        DELETE FROM v2_evidence_links WHERE dataset = {d} AND source_id = {s};
        DELETE FROM v2_physical_rows WHERE dataset = {d} AND source_id = {s};
        DELETE FROM v2_mapping_corrections WHERE dataset = {d} AND receipt->>'sourceId' = {s};
        DELETE FROM v2_catalog_correction WHERE dataset = {d} AND kind = 'evidence_link' AND key::jsonb->>0 = ANY({named});
        DELETE FROM v2_catalog_concept WHERE dataset = {d} AND catalog_version IN (
            SELECT catalog_version FROM v2_catalog_concept WHERE dataset = {d} AND record->'evidence'->'chunks' ?| {named});
        DO $st$ BEGIN IF to_regclass('v2_stated_terms') IS NOT NULL THEN
            DELETE FROM v2_stated_terms WHERE dataset = {d} AND source_id = {s}; END IF; END $st$;
        DELETE FROM v2_uploaded_source WHERE source_id = {s};
        COMMIT;""")
    server.catalog_previews.pop(dataset, None)
    server.source_pins.pop(sid, None)
    server.evidence.source_pins.pop(sid, None)


def attach(server, evidence_dir):
    """At server start: finish what an interrupted add or remove left, then list the ready uploads."""
    server.uploads = Stage()
    server.uploads_dir = Path(evidence_dir) / "uploads" if evidence_dir is not None else None
    if not _storable(server):
        return
    for row in _rows(server):
        if row["state"] == "ready":
            _register(server, row)
        else:
            _pin(server, row)
            _purge(server, row)


def _storable(server):
    return None not in (server.review_store, server.evidence, server.chunk_index, server.evidence_links, server.uploads_dir)


# ---------------------------------------------------------------- stage, link, add, remove

def owner_of(req, principal, dataset):
    return Progress.owner(principal, req.session_token(), dataset)


def stage(req, principal, dataset, payload, result):
    """Hold the file and its OCR result for this session. `result["evidence"]` is kept for add, as for a prepared source."""
    req.server.uploads.put(Staged(dataset, owner_of(req, principal, dataset), deepcopy(
        {k: result[k] for k in ("source", "pages")}), payload, deepcopy(result.get("evidence"))))
    return result["source"]["sha256"]


def _run(server, item):
    """Pipeline A as `index_chunks` and `link_evidence` run it for a prepared source, with nothing written."""
    try:
        scoped, sid = _scoped(server, item), item.source_id
        quotes = {o["id"]: o["quote"] for o in item.mapped["observations"]}
        labels = [m["agentLabel"] for m in item.mapped["mappings"] if "agentLabel" in m]
        labels += [{"definitionId": m["path1"]["selected"], "quote": quotes[m["observationId"]]}
                   for m in item.mapped["mappings"] if m.get("path1", {}).get("selected")]
        units = (units_from_observations(item.mapped["observations"]) if item.mime.startswith("audio/")   # as for dataset audio
                 else units_from_pages(item.pages))
        text, rows, _ = server.chunk_index.rows(
            scope=item.dataset, source_id=sid, revision=item.sha, units=units, kind="document",
            embedder=server.chunk_embedder, labels=labels)
        rows.sort(key=lambda r: r["order"])
        record = scoped["sources"][-1]
        links = build_links(scoped, rows, Path1Mapper(scoped, server.mapping_embedder), server.interpreter,
                            server.keys_of(server.workspaces[item.dataset]), title=record["title"], source_kind=record["kind"], artifact=text,
                            progress=item.progress)
        links = merge_links(links, template_links(scoped, rows))
        now = datetime.now(timezone.utc).isoformat()
        for k in links:
            k.setdefault("recorded_at", now)
        item.rows, item.text, item.links = rows, text, sorted(links, key=lambda k: (k["span"]["start"], k["chunk_id"]))
        item.state = "linked"
    except Exception as error:   # the provider or a prompt failed; nothing was written and the admin may run it again
        log.warning("upload link run failed: %s", type(error).__name__)
        item.error = f"The file could not be linked ({type(error).__name__}). Nothing was saved. Run it again."
        item.state = "failed"


def _scoped(server, item):
    workspace = server.workspaces[item.dataset]
    return {**workspace, "sources": [*(s for s in workspace["sources"] if s["id"] != item.source_id),
                                     record_of({"source_id": item.source_id, "title": item.title, "mime": item.mime})]}


def _shown(workspace, item):
    """Links in the shape `GET /api/evidence-links` gives."""
    cards, out = load_cards(workspace), []
    for k in item.links:
        row = {"canonical_definition_id": None, "entity_keys": [], **k}
        row = {n: v for n, v in row.items() if not (n in RECORD_FIELDS and v is None)}
        out.append({**row, "identityKeys": found} if (found := identity_keys(row, cards)) else row)
    return out


def _view(server, item):
    return {"uploadId": item.sha, "state": item.state, "done": item.done, "total": item.total, "error": item.error,
            "source": {"id": item.source_id, "title": item.title, "mimeType": item.mime, "sha256": item.sha},
            "passages": [{"chunkId": r["chunk_id"], "page": r["page"], "text": r["text"]} for r in item.rows],
            "links": _shown(server.workspaces[item.dataset], item),
            "degraded": sum(k["status"] == "degraded" for k in item.links), "openToRestricted": item.opened}


def _counts(server, dataset, sid, already, opened):
    """`opened`: the stored choice, which a second add never changes; the page shows it, not what was ticked."""
    return {"sourceId": sid, "passages": len(server.chunk_index.read(dataset, sid)),
            "links": len(server.evidence_links.read(dataset, sid)), "already": already, "openToRestricted": bool(opened)}


def _add(req, principal, item, opened=False):
    server, sid = req.server, item.source_id
    if not _storable(server):
        raise Refused(503, "Private PostgreSQL access is unavailable")
    with server.evidence_write_lock:
        req.require_active_editor(principal, item.dataset, sid,
                                  server.workspaces[item.dataset]["knowledge"]["structured"]["modelSource"])
        row = _row(server, sid)
        if row is not None and row["state"] != "ready":      # an earlier failure whose clean-up also failed
            _pin(server, row)
            _purge(server, row)
            row = None
        if row is not None and item.state in ("linked", "added"):
            item.state, item.opened = "added", row["open_to_restricted"]       # the choice is fixed when the file is added
            return _counts(server, item.dataset, sid, True, item.opened)
        if item.state == "added":      # added, then removed: the preview is still held
            item.state, item.opened = "linked", None
        if item.state != "linked":
            raise Refused(409, "Run the linking first. Only a linked file can be added.")
        row = {"dataset": item.dataset, "sha256": item.sha, "source_id": sid, "title": item.title, "mime": item.mime,
               "bytes": len(item.payload)}
        try:
            server.review_store.sql(
                "INSERT INTO v2_uploaded_source (dataset, sha256, source_id, title, mime, bytes, actor, state, open_to_restricted) VALUES ("
                f"{_lit(item.dataset)}, {_lit(item.sha)}, {_lit(sid)}, {_lit(item.title)}, {_lit(item.mime)}, "
                f"{len(item.payload)}, {_lit(principal['id'])}, 'adding', {'true' if opened else 'false'});")
            _pin(server, row)
            folder = _folder(server, item.dataset)
            folder.mkdir(parents=True, mode=0o700, exist_ok=True)
            part = folder / (item.sha + ".part")
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as stream:
                stream.write(item.payload)
                stream.flush()
                os.fsync(stream.fileno())
            part.replace(folder / (item.sha + SUFFIX[item.mime]))
            server.evidence.save(_scoped(server, item), item.mapped)
            defined = {}
            for k in item.links:
                if k["definition_id"]:
                    defined.setdefault(k["chunk_id"], set()).add(k["definition_id"])
            server.chunk_index.write(sid, item.sha, item.text, [
                {**r, "labels": sorted(set(r["labels"]) | defined.get(r["chunk_id"], set()))} for r in item.rows])
            server.evidence_links.replace(item.dataset, sid, item.links)
            set_ready(server, sid)
            _register(server, row)
        except Exception as error:
            log.exception("upload add failed: %s", type(error).__name__)
            try:
                _purge(server, row)
            except Exception as again:     # the next add or the next start purges it
                log.warning("upload clean-up failed: %s", type(again).__name__)
            raise Refused(500, "The file could not be saved. Nothing was saved. Try again.") from None
        item.state, item.opened = "added", opened
        return _counts(server, item.dataset, sid, False, opened)


def _remove(req, principal, dataset, sid):
    server = req.server
    if not _storable(server):
        raise Refused(503, "Private PostgreSQL access is unavailable")
    with server.evidence_write_lock:
        req.require_active_editor(principal, dataset, sid)
        row = _row(server, sid)
        if row is None or row["dataset"] != dataset:
            raise Refused(404, "This is not an uploaded file of this dataset")
        if any(sid in r["sourceIds"] for r in server.releases.history(dataset)):
            raise Refused(409, "A published release cites this file. It stays, so that the release keeps its evidence.")
        if any(r["status"] == "written" for r in server.physical_rows.read(dataset, sid)):
            raise Refused(409, "Rows of this file are already written to a table. The file stays as their evidence.")
        server.review_store.sql(f"UPDATE v2_uploaded_source SET state = 'removing' WHERE source_id = {_lit(sid)};")
        _purge(server, row)
        return {"sourceId": sid, "removed": True}


# ---------------------------------------------------------------- routes

def _body(req, allowed, required):
    size = int(req.headers.get("Content-Length", "0"))
    if not 0 < size <= MAX_BODY or req.headers.get("Transfer-Encoding") or req.headers.get_content_type() != "application/json":
        raise ValueError
    body = json.loads(req.rfile.read(size))
    if not isinstance(body, dict) or not required <= set(body) <= allowed:
        raise ValueError
    return body


def handle(req, method):
    principal = req.principal()
    if principal is None:
        return
    server, path = req.server, urlsplit(req.path)
    try:
        if method == "GET":
            wanted = {"/api/upload": {"dataset", "id"}, "/api/uploads": {"dataset"}}.get(path.path)
            if wanted is None:
                raise Refused(404, "Action unavailable")
            query = parse_qs(path.query, strict_parsing=True, max_num_fields=2)
            if set(query) != wanted or any(len(v) != 1 for v in query.values()):
                raise ValueError
            body = {k: v[0] for k, v in query.items()}
        else:
            fields = {"/api/upload/link": {"dataset", "uploadId"}, "/api/upload/add": {"dataset", "uploadId"},
                      "/api/upload/remove": {"dataset", "sourceId", "confirm"}}.get(path.path)
            if fields is None:
                raise Refused(404, "Action unavailable")
            body = _body(req, fields | {"/api/upload/link": {"again"}, "/api/upload/add": {"openToRestricted"}}.get(path.path, set()), fields)
        dataset = body["dataset"]
        if not all(isinstance(body.get(k, ""), str) for k in ("dataset", "uploadId", "sourceId")):
            raise ValueError
        workspace = server.workspaces.get(dataset)
        if workspace is None or principal["role"] != "admin" or not chunk_visible(workspace, principal, ""):
            raise Refused(403, "Uploads require an admin account with access to this dataset and its model")
        if path.path == "/api/upload/remove":
            if body["confirm"] is not True:
                raise ValueError
            return req.send_json(200, _remove(req, principal, dataset, body["sourceId"]))
        owner = owner_of(req, principal, dataset)
        if path.path == "/api/uploads":
            return req.send_json(200, {"uploads": [{"uploadId": i.sha, "title": i.title, "state": i.state}
                                                   for i in server.uploads.of(owner)]})
        item = server.uploads.get(owner, body.get("uploadId") or body.get("id"))
        if item is None:
            raise Refused(404, "This file is not held for this session. Upload it again.")
        if not chunk_visible(workspace, principal, item.source_id):
            raise Refused(403, "Source access withheld for this account")
        if path.path == "/api/upload":
            return req.send_json(200, mask_extracted(_view(server, item)))
        if path.path == "/api/upload/add":
            if not isinstance(body.get("openToRestricted", False), bool):      # only the JSON true opens a file
                raise ValueError
            return req.send_json(200, _add(req, principal, item, body.get("openToRestricted", False)))
        if not isinstance(body.get("again", False), bool):
            raise ValueError
        if server.chunk_index is None or item.mapped is None:
            raise Refused(503, "This file cannot be linked: the evidence store or its model mapping is unavailable")
        with server.uploads.lock:
            start = item.state == "staged" or (body.get("again") is True and item.state in ("linked", "failed"))
            if start:
                item.state, item.error, item.done, item.total = "running", None, 0, 0
                item.rows, item.links = [], []
        if start:
            Thread(target=_run, args=(server, item), daemon=True, name="upload-link").start()
        return req.send_json(202, {"state": item.state})
    except Refused as error:
        req.send_json(error.status, {"error": str(error)})
    except OcrError as error:
        req.send_editor_error(error)
    except PilotDatabaseError:
        req.send_json(503, {"error": "Private PostgreSQL access is unavailable"})
    except (ValueError, UnicodeError, KeyError, TypeError):
        req.send_json(400, {"error": "Invalid upload request"})
