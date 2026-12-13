"""Stage 2B (plan 2026-12-08): originals in the Lance table `media`."""
from hashlib import sha256
from pathlib import Path
import os
import threading
from types import SimpleNamespace

import pytest

from semantic_pipeline_v2 import chunk_index, media_store
from semantic_pipeline_v2.originals import MAX_ORIGINAL_BYTES, Original
from test_chunk_index import SPACE

SID = "ds:source:s1"


def new(tmp_path):
    return chunk_index.ChunkIndex(tmp_path, SPACE)


def put(index, payload, source=SID, kind="original", **extra):
    return index.media.put(payload, kind=kind, mime="application/pdf", source_id=source,
                           revision=sha256(payload).hexdigest(), **extra)


def folder_files(tmp_path):
    return [p for p in (tmp_path / "lance" / "media.lance").rglob("*") if p.is_file()]


def test_b4_round_trip_hash_identity_and_one_row(tmp_path):
    index = new(tmp_path)
    payload = b"%PDF-1.7\n" + os.urandom(2000)
    assert put(index, payload) == put(index, payload) == sha256(payload).hexdigest()
    assert len(index.media.rows(SID)) == 1
    row = index.media.find(SID, sha256(payload).hexdigest())
    assert set(row) == set(media_store.META) and row["size"] == len(payload)
    assert index.media.find(SID, "0" * 64) is None
    with index.media.open(row["media_id"], SID) as (size, stream):
        assert size == len(payload) and stream.read(len(payload)) == payload
        stream.seek(5)
        assert stream.read(10) == payload[5:15]
    with pytest.raises(ValueError):
        index.media.put(payload, kind="thumbnail", mime="image/png", source_id=SID, revision="r")


def test_the_same_bytes_under_two_sources_make_two_rows(tmp_path):
    index, payload = new(tmp_path), b"same" * 100
    put(index, payload, SID), put(index, payload, "ds:source:b")
    index.media.remove(SID)
    assert index.media.rows(SID) == [] and len(index.media.rows("ds:source:b")) == 1


def test_a_new_original_replaces_the_old_one_and_its_bytes(tmp_path):
    index, marker = new(tmp_path), os.urandom(32)
    put(index, b"x" * 5000 + marker)
    second = put(index, b"y" * 5000)
    assert [r["media_id"] for r in index.media.rows(SID)] == [second]
    assert not [p for p in folder_files(tmp_path) if marker in p.read_bytes()]


def test_an_old_index_creates_no_media_table_until_the_first_put(tmp_path):
    index = new(tmp_path)
    assert index.media.rows(SID) == [] and index.media.find(SID, "a" * 64) is None and index.media.remove(SID) == 0
    assert "media" not in index.db.table_names()
    put(index, b"abc")
    assert "media" in index.db.table_names()


def test_b5_sixty_four_mib_is_stored_and_one_byte_more_is_not(tmp_path):
    index, big = new(tmp_path), os.urandom(MAX_ORIGINAL_BYTES)
    media_id = put(index, big)
    with index.media.open(media_id, SID) as (size, stream):
        assert size == MAX_ORIGINAL_BYTES
        stream.seek(size - 10)
        assert stream.read(10) == big[-10:]
    assert put(index, big + b"x", "ds:source:b") is None
    assert index.media.rows("ds:source:b") == []


def test_b6_scans_never_load_bytes(tmp_path):
    index = new(tmp_path)
    put(index, b"hello" * 100)
    assert "bytes" not in index.table.schema.names
    assert set(index.media.rows(SID)[0]) == set(media_store.META) == set(index.media.find(SID, sha256(b"hello" * 100).hexdigest()))
    assert "bytes" not in media_store.META


def test_b12_removal_leaves_no_copy_of_the_bytes(tmp_path):
    index, marker = new(tmp_path), os.urandom(32)
    put(index, b"x" * 5000 + marker)
    assert [p for p in folder_files(tmp_path) if marker in p.read_bytes()]
    index.remove(SID)
    assert index.media.rows(SID) == []
    assert not [p for p in folder_files(tmp_path) if marker in p.read_bytes()]


def test_b21_one_mib_costs_under_one_point_two(tmp_path):
    index = new(tmp_path)
    put(index, b"a")
    size = lambda: sum(p.stat().st_size for p in folder_files(tmp_path))
    before = size()
    put(index, os.urandom(1 << 20), "ds:source:b")
    assert size() - before < 1.2 * (1 << 20)


def test_the_switch():
    assert media_store.enabled({"V2_MEDIA_STORE": "0"}) is False and media_store.enabled({}) is True


# ---- served
def original(payload, digest=None, size=None):
    return SimpleNamespace(digest=digest or sha256(payload).hexdigest(), size=len(payload) if size is None else size)


def test_served_from_a_row(tmp_path):
    index, payload = new(tmp_path), os.urandom(200_000)
    put(index, payload)
    with media_store.served(index.media, SID, original(payload), retain=True) as (status, size, stream):
        assert (status, size) == ("available", len(payload)) and stream.read() == payload
    with media_store.served(index.media, SID, original(payload), retain=False) as (status, size, stream):
        assert (status, size, stream) == ("available", len(payload), None)


def test_served_changed_when_the_bytes_do_not_match_the_digest(tmp_path):
    index, payload = new(tmp_path), os.urandom(5000)
    put(index, payload)
    # the row is found by the digest, so the stored row is made to disagree with its own name
    index.media._table().update(where="kind = 'original'", values={"media_id": "f" * 64})
    with media_store.served(index.media, SID, original(payload, digest="f" * 64), retain=True) as (status, _, stream):
        assert status == "changed" and stream is None


def test_served_falls_back_to_the_file_without_a_row(tmp_path):
    index, payload = new(tmp_path), b"on disk"
    (tmp_path / "f.txt").write_bytes(payload)
    disk = Original(tmp_path, Path("f.txt"), sha256(payload).hexdigest(), len(payload))
    with media_store.served(index.media, SID, disk, retain=True) as (status, size, stream):
        assert (status, size, stream.read()) == ("available", len(payload), payload)
    with media_store.served(index.media, SID, None, retain=False) as (status, _, _):
        assert status == "unsupported"


# ---- review fixes
def data_files(tmp_path):
    return {p.name for p in folder_files(tmp_path) if p.parent.name == "data"}


def test_c1_threads_putting_and_removing_do_not_corrupt_the_table(tmp_path):
    index, errors, payloads = new(tmp_path), [], {}

    def work(n):
        try:
            for i in range(6):
                source, data = f"ds:source:{n}-{i}", os.urandom(3000) + bytes([n, i])
                payloads[source] = data
                put(index, data, source)
                if i:
                    index.media.remove(f"ds:source:{n}-{i - 1}")
        except Exception as error:   # noqa: BLE001
            errors.append(error)
    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    fresh = new(tmp_path)
    rows = fresh.media._table().search().select(media_store.META).limit(1000).to_list()
    assert {r["source_id"] for r in rows} == {f"ds:source:{n}-5" for n in range(4)}
    for row in rows:
        with fresh.media.open(row["media_id"], row["source_id"]) as (_, stream):
            assert sha256(stream.read(10**6)).hexdigest() == row["media_id"] == sha256(payloads[row["source_id"]]).hexdigest()


def test_i1_a_purge_leaves_the_other_originals_files_alone(tmp_path):
    index, marker = new(tmp_path), os.urandom(32)
    put(index, os.urandom(4000) + marker, "a")
    put(index, os.urandom(4000), "b"), put(index, os.urandom(4000), "c")
    before = data_files(tmp_path)
    index.media.remove("a")
    after = data_files(tmp_path)
    assert len(before) == 3 and len(after & before) == 2 and len(after) == 2
    assert not [p for p in folder_files(tmp_path) if marker in p.read_bytes()]


def test_i2_a_failed_purge_is_retried_by_the_next_call(tmp_path, monkeypatch):
    index, marker = new(tmp_path), os.urandom(32)
    put(index, b"x" * 3000 + marker, "a")
    table, real, calls = index.media._table(), None, []
    real = type(table).optimize

    def flaky(self, *a, **k):
        if not calls:
            calls.append(1)
            raise OSError("disk full")
        return real(self, *a, **k)
    monkeypatch.setattr(type(table), "optimize", flaky)
    with pytest.raises(OSError):
        index.media.remove("a")
    assert [p for p in folder_files(tmp_path) if marker in p.read_bytes()]
    index.media.remove("a")                       # nothing left to delete, yet the purge runs again
    assert not [p for p in folder_files(tmp_path) if marker in p.read_bytes()]


def test_i2_a_failed_purge_in_a_replacement_raises_and_the_next_put_succeeds(tmp_path, monkeypatch):
    index = new(tmp_path)
    put(index, b"first" * 100)
    table = index.media._table()
    real, calls = type(table).optimize, []

    def flaky(self, *a, **k):
        if not calls:
            calls.append(1)
            raise OSError("disk full")
        return real(self, *a, **k)
    monkeypatch.setattr(type(table), "optimize", flaky)
    with pytest.raises(OSError):
        put(index, b"second" * 100)
    third = put(index, b"second" * 100)
    assert [r["media_id"] for r in index.media.rows(SID)] == [third]


def test_m_the_original_is_found_by_its_bytes_not_its_revision(tmp_path):
    index, payload = new(tmp_path), b"same bytes" * 50
    index.media.put(payload, kind="original", mime="x", source_id=SID, revision="the revision string")
    index.media.put(payload, kind="original", mime="x", source_id=SID, revision="another revision")
    assert index.media.find(SID, sha256(payload).hexdigest())["media_id"] == sha256(payload).hexdigest()


def test_m_served_falls_back_to_the_file_when_the_row_vanishes(tmp_path, monkeypatch):
    index, payload = new(tmp_path), b"on disk and in lance" * 20
    put(index, payload)
    (tmp_path / "f.txt").write_bytes(payload)
    disk = Original(tmp_path, Path("f.txt"), sha256(payload).hexdigest(), len(payload))
    monkeypatch.setattr(media_store.MediaStore, "open", lambda self, *a: (_ for _ in ()).throw(KeyError("no such media")))
    with media_store.served(index.media, SID, disk, retain=True) as (status, size, stream):
        assert (status, size, stream.read()) == ("available", len(payload), payload)
