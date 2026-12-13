"""Media store: the originals of evidence, in the Lance table `media` next to `chunks` (stage 2B, plan 2026-12-08).

The bytes sit in a blob column. Every read but `open` selects `META`, so a scan never loads them. The table is
created on the first `put`: opening an index that never stored an original creates nothing.
"""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from tempfile import SpooledTemporaryFile
import os
import threading
import warnings

from .chunk_index import _q
from .originals import BLOCK_SIZE, MAX_ORIGINAL_BYTES, checked_original

# ponytail: one lock for one process (the server). A purge deletes the files of an uncommitted add, so put and remove
# never overlap. A second writer process (a CLI next to the server) is not supported; it would also hold a stale handle.
_LOCK = threading.Lock()
TABLE = "media"
KINDS = ("original", "page_image", "embedded_image", "video_frame")


def enabled(env=os.environ):
    """`V2_MEDIA_STORE=0` stops new ingests from writing here; rows that exist are still read."""
    return env.get("V2_MEDIA_STORE", "1") != "0"


def _schema():
    import pyarrow as pa
    s, i = pa.string(), pa.int64()
    blob = pa.field("bytes", pa.large_binary(), metadata={"lance-encoding:blob": "true"})
    return pa.schema([("media_id", s), ("kind", s), blob, ("mime", s), ("size", i), ("source_id", s),
                      ("revision", s), ("parent", s), ("page", i), ("seconds", pa.float64()),
                      ("created_at", pa.timestamp("us", tz="UTC"))])


META = [n for n in _schema().names if n != "bytes"]   # every read but `open` selects these only


class MediaStore:
    def __init__(self, db):
        self.db, self._t = db, None

    def _table(self, create=False):
        if self._t is None:
            try:
                self._t = self.db.open_table(TABLE)
            except ValueError:   # no table yet
                if create:   # callers hold _LOCK, so two first puts cannot race here
                    self._t = self.db.create_table(TABLE, schema=_schema())
        return self._t

    def _purge(self, table):
        """Make the deleted bytes leave the disk. Never tag this table: a tag keeps the bytes."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)   # "removing versions", the point of the call
            # one row per fragment: the survivors' files stay as they are instead of being rewritten into one
            table.optimize(cleanup_older_than=timedelta(0), delete_unverified=True,
                           compaction_options={"target_rows_per_fragment": 1})

    def put(self, payload, *, kind, mime, source_id, revision, parent=None, page=None, seconds=None):
        """Store `payload`; return its sha256, or None above the cap. One row per (source, kind, media id)."""
        if kind not in KINDS:
            raise ValueError(f"unknown media kind {kind!r}")
        if len(payload) > MAX_ORIGINAL_BYTES:
            return None
        with _LOCK:
            return self._put(payload, kind, mime, source_id, revision, parent, page, seconds)

    def _put(self, payload, kind, mime, source_id, revision, parent, page, seconds):
        import pyarrow as pa
        media_id, table = sha256(payload).hexdigest(), self._table(True)
        mine = f"source_id = {_q(source_id)} AND kind = {_q(kind)}"
        if table.count_rows(f"{mine} AND media_id = {_q(media_id)}"):
            return media_id
        if kind == "original" and table.count_rows(mine):   # a new revision replaces the old original
            table.delete(mine)
            self._purge(table)   # a failure here raises; the next put finds no old row and still adds
        row = {"media_id": media_id, "kind": kind, "bytes": {"data": payload}, "mime": mime, "size": len(payload),
               "source_id": source_id, "revision": revision, "parent": parent, "page": page, "seconds": seconds,
               "created_at": datetime.now(timezone.utc)}
        table.add(pa.Table.from_pylist([row], schema=table.schema))
        return media_id

    def _where(self, where, limit):
        table = self._table()
        return [] if table is None else table.search().where(where).select(META).limit(limit).to_list()

    def find(self, source_id, digest, kind="original"):
        """The stored file of this source with these bytes (the id is the sha256); the revision string is not used."""
        rows = self._where(f"source_id = {_q(source_id)} AND kind = {_q(kind)} AND media_id = {_q(digest)}", 1)
        return rows[0] if rows else None

    def rows(self, source_id):
        return self._where(f"source_id = {_q(source_id)}", 100000)

    @contextmanager
    def open(self, media_id, source_id):
        """(size, stream) of one stored file; `stream` has `read(n)` and `seek(n)`. Read it in blocks."""
        table = self._table()
        found = [] if table is None else (table.search().where(f"source_id = {_q(source_id)} AND media_id = {_q(media_id)}")
                                          .select(["media_id"]).with_row_id(True).limit(1).to_list())
        if not found:
            raise KeyError("no such media")
        try:
            handle = table.fetch_blob_files("bytes", [found[0]["_rowid"]])[0]
        except ValueError as gone:          # the row was removed between the search and the fetch
            raise KeyError("no such media") from gone
        try:
            yield handle.size(), handle
        finally:
            handle.close()

    def remove(self, source_id):
        with _LOCK:
            table = self._table()
            if table is None:
                return 0
            count = table.count_rows(f"source_id = {_q(source_id)}")
            if count:
                table.delete(f"source_id = {_q(source_id)}")
            self._purge(table)   # also when nothing matched: a purge that failed last time is retried
            return count


@contextmanager
def served(media, source_id, original, *, retain):
    """(status, size, stream) as `originals.checked_original` gives, from the media table when it holds the pinned
    bytes of this source, else from the file on disk. The bytes are hashed on every read, as the disk path does."""
    row = media.find(source_id, original.digest) if media is not None and original is not None else None
    if row is None:
        with checked_original(original, retain=retain) as out:
            yield out
        return
    with ExitStack() as stack:
        try:
            size, stream = stack.enter_context(media.open(row["media_id"], source_id))
        except KeyError:   # the row went between find and open (a concurrent remove)
            stack.close()
            with checked_original(original, retain=retain) as out:
                yield out
            return
        copy = stack.enter_context(SpooledTemporaryFile(max_size=256 * 1024)) if retain else None
        checksum = sha256()
        for block in iter(lambda: stream.read(BLOCK_SIZE), b""):
            checksum.update(block)
            if copy is not None:
                copy.write(block)
        if checksum.hexdigest() != original.digest or (original.size is not None and size != original.size):
            yield "changed", size, None
            return
        if copy is not None:
            copy.seek(0)
        yield "available", size, copy
