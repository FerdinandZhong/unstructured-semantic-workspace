"""Stage 2B (plan 2026-12-08): a chunk row is an evidence unit; an old index opens, gains the columns and reads the same."""
import lancedb
import pyarrow as pa
import pytest

from semantic_pipeline_v2 import chunk_index
from semantic_pipeline_v2.core import EmbeddingSpace
from test_chunk_index import REV1, SPACE, KeywordEmbedder, ingest

NEW = chunk_index._schema
ID = "ds:source:s1"


TRANSCRIPT = [{"text": f"Turn {i}. firing temperature " * 10, "element": "transcript", "speaker": "RM",
               "startSeconds": i * 10.0, "endSeconds": i * 10.0 + 9} for i in range(3)]


def old_index(tmp_path, monkeypatch, change=lambda f: None):
    """An index written with the pre-2B schema (a field `change` returns replaces the evidence field of that name)."""
    def schema(d):
        return pa.schema([change(f) or f for f in NEW(d) if f.name not in chunk_index.EVIDENCE or change(f)])
    monkeypatch.setattr(chunk_index, "_schema", schema)
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    ingest(index, REV1, embedder=KeywordEmbedder())
    monkeypatch.setattr(chunk_index, "_schema", NEW)
    return index


def names(tmp_path):
    return lancedb.connect(str(tmp_path / "lance")).open_table("chunks").schema.names


def test_b1_b2_an_old_index_gains_the_columns_and_reads_the_same(tmp_path, monkeypatch):
    old = old_index(tmp_path, monkeypatch)
    count, before = old.table.count_rows(), old.read("ds", ID)
    query = KeywordEmbedder().embed(["kiln"])[0]
    found = old.search(["ds"], "firing temperature", query)["rows"]
    assert not set(chunk_index.EVIDENCE) & set(names(tmp_path))
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    assert set(chunk_index.EVIDENCE) <= set(index.table.schema.names)
    assert str(index.table.schema.field("region").type) == "list<item: double>"
    assert index.table.count_rows() == count and index.read("ds", ID) == before
    assert index.read_revision(ID, REV1) == before
    hits = index.search(["ds"], "firing temperature", query)["rows"]
    assert hits == found and not set(chunk_index.EVIDENCE) & set(hits[0])
    assert not set(chunk_index.EVIDENCE) & set(before[0])
    assert {chunk_index.modality_of(r) for r in index.table.to_arrow().to_pylist()} == {"text"}
    assert all(chunk_index.locator(r) is None for r in before)
    assert "media" not in lancedb.connect(str(tmp_path / "lance")).table_names()


def test_b3_a_wrong_type_still_fails_closed(tmp_path, monkeypatch):
    old_index(tmp_path, monkeypatch, change=lambda f: pa.field("media_id", pa.int64()) if f.name == "media_id" else None)
    with pytest.raises(ValueError, match="persisted chunk schema mismatch"):
        chunk_index.ChunkIndex(tmp_path, SPACE)


def test_b3_another_embedding_space_fails_closed_and_adds_nothing(tmp_path, monkeypatch):
    old_index(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="embedding space mismatch"):
        chunk_index.ChunkIndex(tmp_path, EmbeddingSpace("test-vectors", "mechanical", 8, "chunk-retrieval"))
    assert not set(chunk_index.EVIDENCE) & set(names(tmp_path))


def test_b3_a_row_of_another_space_fails_closed_and_adds_nothing(tmp_path, monkeypatch):
    old = old_index(tmp_path, monkeypatch)
    old.table.update(where="embedding_space IS NOT NULL", values={"embedding_space": "another-space"})
    with pytest.raises(ValueError, match="persisted row embedding space mismatch"):
        chunk_index.ChunkIndex(tmp_path, SPACE)
    assert not set(chunk_index.EVIDENCE) & set(names(tmp_path))


def test_a4_two_openers_one_loses_the_race_and_continues(tmp_path, monkeypatch):
    """The other opener adds the columns between our check and our add: re-open, check again, continue."""
    old_index(tmp_path, monkeypatch)
    from lancedb.table import LanceTable
    real, calls = LanceTable.add_columns, []

    def racing(self, transforms):
        real(self, transforms)               # the other opener wins
        if not calls:
            calls.append(1)
            raise RuntimeError("Retryable commit conflict")
    monkeypatch.setattr(LanceTable, "add_columns", racing)
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    assert calls and set(chunk_index.EVIDENCE) <= set(index.table.schema.names)
    assert index.read("ds", ID)


def test_a4_a_failure_that_leaves_the_columns_missing_is_raised(tmp_path, monkeypatch):
    old_index(tmp_path, monkeypatch)
    from lancedb.table import LanceTable

    def broken(self, transforms):
        raise RuntimeError("disk full")
    monkeypatch.setattr(LanceTable, "add_columns", broken)
    with pytest.raises(RuntimeError, match="disk full"):
        chunk_index.ChunkIndex(tmp_path, SPACE)


def test_new_rows_carry_the_evidence_columns(tmp_path):
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    media = "c" * 64
    ingest(index, REV1, embedder=KeywordEmbedder(), media_id=media, modality="audio", units=TRANSCRIPT)
    rows = index.read("ds", ID)
    assert rows and {r["media_id"] for r in rows} == {media} and {r["modality"] for r in rows} == {"audio"}
    assert all("region" not in r for r in rows)          # null region is dropped
    other = chunk_index.ChunkIndex(tmp_path / "t", SPACE)
    ingest(other, REV1, embedder=KeywordEmbedder(), media_id=media)
    assert {r["modality"] for r in other.read("ds", ID)} == {"text"}
    hit = index.search(["ds"], "firing temperature")["rows"][0]
    assert hit["media_id"] == media


def test_b15_locator_of_a_new_row():
    row = {"media_id": "a" * 64, "page": 2, "start_seconds": None, "end_seconds": None, "region": [0.1, 0.2, 0.5, 0.4]}
    assert chunk_index.locator(row) == {"media_id": "a" * 64, "page": 2, "region": [0.1, 0.2, 0.5, 0.4]}
    assert chunk_index.locator({**row, "media_id": None}) is None
    assert chunk_index.modality_of({"modality": None}) == "text" and chunk_index.modality_of({"modality": "video"}) == "video"


def test_only_transcript_rows_take_the_callers_modality(tmp_path):
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    ingest(index, REV1, embedder=KeywordEmbedder(), media_id="c" * 64, modality="audio",
           units=TRANSCRIPT + [{"text": "A note. " * 30}])
    kinds = {(r.get("start_seconds") is not None): r["modality"] for r in index.read("ds", ID)}
    assert kinds == {True: "audio", False: "text"}
    plain = chunk_index.ChunkIndex(tmp_path / "p", SPACE)
    ingest(plain, REV1, embedder=KeywordEmbedder(), modality="audio")
    assert plain.table.to_arrow().to_pylist()[0]["modality"] is None   # no media id: the three stay null


def test_search_concept_on_old_rows_has_none_of_the_three_keys(tmp_path, monkeypatch):
    from test_concept_search import warranty_descriptor
    index = old_index(tmp_path, monkeypatch)
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    got = index.search_concept([warranty_descriptor()], "firing temperature", ["ds"])["rows"]
    assert got and not any(set(chunk_index.EVIDENCE) & set(r) for r in got)


def test_a4_a_column_that_already_exists_is_taken_as_the_other_openers_work(tmp_path, monkeypatch):
    old_index(tmp_path, monkeypatch)
    from lancedb.table import LanceTable
    real, calls = LanceTable.add_columns, []

    def racing(self, transforms):
        real(self, transforms)
        if not calls:
            calls.append(1)
            raise ValueError("column modality already exists")
    monkeypatch.setattr(LanceTable, "add_columns", racing)
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    assert calls and set(chunk_index.EVIDENCE) <= set(index.table.schema.names)
