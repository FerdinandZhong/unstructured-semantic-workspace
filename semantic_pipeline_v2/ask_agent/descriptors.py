"""The descriptor table of a live state for the loop's find_concepts (V2_CONCEPT_SEARCH=1; plan V2.5, action V6).

Built from the dataset's whole workspace: the semantic model file, the published catalog, the reference ontology folder
beside the model and the listed field values. It is stored beside the chunk index (`descriptor-index/<dataset>`) and
rebuilt when the model file or the catalog release changes. Each model row also names the workbook source its table
comes from, so a search that excludes the account's withheld sources leaves out the metrics, fields and values of a
withheld workbook. Embeddings go through an `EmbeddingCache` in the same folder.
"""
import json
import os
from pathlib import Path
import threading

from .. import answer_path as ap
from .. import concept_search as cs
from ..chunk_index import ASK_TIME
from ..core import atomic_json, normalize
from ..definition_cards import ROOT, _helios
from ..embedding_cache import CachedEmbedder, EmbeddingCache

_LOCK = threading.Lock()
_LOADED = {}        # root -> (revision, descriptors)


def enabled():
    return os.environ.get("V2_CONCEPT_SEARCH", "").strip() == "1"


def _model(workspace):
    st = workspace["knowledge"]["structured"]
    src = next(s for s in workspace["sources"] if s["id"] == st["modelSource"])
    return st["modelSource"], src["citation"]


def rows(workspace, concepts, entity_keys):
    """Descriptor rows of one dataset: `concept_search.descriptor_rows` plus the workbook source of each model row."""
    ds = workspace["id"]
    model_source, citation = _model(workspace)
    records = normalize((ROOT / citation["path"]).read_bytes(), citation["sha256"])["records"]
    graph = cs.model_graph(ds, records)
    values = {}
    for r in records:
        if r["source_id"].split("/")[1] != "field":
            continue
        if (r["semantics"].get("role") or _helios(r["source_metadata"]).get("role")) in ("identifier", "measure", "time", "audit"):
            continue
        table, column = r["source_id"].split("/")[-2:]
        listed = entity_keys.values(table, column)
        if 0 < len(listed) <= ap.LISTED_VALUES and all(len(v) <= 40 for v in listed):      # the card's rule
            values[graph["fields"][table, column]] = sorted(listed)
    folder = ROOT.joinpath(*Path(citation["path"]).parts[:2], "ontology")      # demo_data/<pack>/ontology
    out = cs.descriptor_rows(ds, records=records, model_source=model_source, catalog=concepts,
                             ontology=cs.load_ontology(folder) if folder.is_dir() else None, values=values)
    workbooks = {}
    for s in workspace["sources"]:
        for t in (s.get("structuredImport") or {}).get("tables") or ():
            workbooks.setdefault(str(t.get("name", "")).lower(), []).append(s["id"])
    for r in out:
        ident = r["resolves_to"][0] if r["kind"] == "value" and r["resolves_to"] else r["id"]
        table = graph["tables"].get(ident) or graph["metrics"].get(ident, {}).get("table")
        r["source_ids"] = list(dict.fromkeys([*r["source_ids"], *workbooks.get(str(table).lower(), ())]))
    return out, graph


def load(root, workspace, concepts, entity_keys, *, space, live=None, revision=None):
    """{"index", "graph", "embedder", "lock"} for one dataset, built once per revision (the model file's digest and
    the catalog release). `live` embeds what the cache lacks; without it the meaning leg is off."""
    root = Path(root)
    revision = json.dumps([_model(workspace)[1]["sha256"], revision], default=str)
    with _LOCK:
        held = _LOADED.get(root)
        if held and held[0] == revision:
            return held[1]
        embedder = CachedEmbedder(EmbeddingCache(root / "embedding-cache"), live, space_id=space.identity, autosave=True) \
            if live is not None else None
        index = cs.DescriptorIndex(root, space)
        built, graph = rows(workspace, concepts, entity_keys)
        stamp = root / "revision.json"
        if index.table is None or not stamp.exists() or json.loads(stamp.read_text()) != revision:
            # at Ask time, under the lock: the short limit of an Ask-time embedding (chunk_index.ASK_TIME), so the wait
            # of this and every other request is bounded (A10 fix round)
            token = ASK_TIME.set(True)
            try:
                done = index.build(built, embedder)
            finally:
                ASK_TIME.reset(token)
            if embedder is not None and done["status"] != "embedded":
                # the rows are written for the keyword leg, but the build is not recorded: a later request tries again
                return {"index": index, "graph": graph, "embedder": embedder, "lock": _LOCK}
            atomic_json(stamp, revision)
        found = {"index": index, "graph": graph, "embedder": embedder, "lock": _LOCK}
        _LOADED[root] = (revision, found)
        return found
