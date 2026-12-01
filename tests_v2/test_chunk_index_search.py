"""Text leg of the chunk index (plan 2026-11-26-v2-indexing, IX-1 and IX-2): Chinese keywords, phrase queries, and
a query the index rejects. Vectors are 4-dimensional mechanical test vectors, not model embeddings."""

from multimedia_rag import chunking as v1
from semantic_pipeline_v2 import chunk_index
from test_chunk_index import REV1, SPACE, KeywordEmbedder, ingest, prose

CONTRACT = [{"text": t} for t in (
    "## 一、标的物\n\n产品名称：山地车架，数量：120件，单价：850元。",
    "## 二、质量标准\n\n按国家标准执行，出卖人提供合格证明。",
    "## 三、质量保证期\n\n质量保证期为自交货之日起十二个月。",
    "## 四、交货期限\n\n出卖人应于2026年12月1日前交货。",
)]


def chinese_index(tmp_path):
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    ingest(index, REV1, "ds:source:kiln", embedder=KeywordEmbedder())
    index.ingest(scope="ds", source_id="ds:source:contract", revision=REV1, units=CONTRACT, kind="document",
                 config=v1.ChunkConfig(strategy="character", size=100, overlap=0), embedder=KeywordEmbedder())
    return index


# IX-1
def test_chinese_keyword_finds_the_stating_passage_by_the_text_leg_alone(tmp_path):
    index = chinese_index(tmp_path)
    for word in ("质量保证期", "保证期", "交货期限"):
        rows = index.search(["ds"], word, None, limit=10)["rows"]
        assert any(word in r["text"] and r["source_id"] == "ds:source:contract" for r in rows), word


# IX-1, English must still work on the same index
def test_english_keyword_still_finds_its_passage(tmp_path):
    rows = chinese_index(tmp_path).search(["ds"], "firing temperature", None, limit=10)["rows"]
    assert rows and "firing temperature" in rows[0]["text"]


# IX-2
def test_phrase_query_in_quotes_returns_a_result_never_an_exception(tmp_path):
    index = chinese_index(tmp_path)
    vector = KeywordEmbedder().embed(["kiln"])[0]
    for query in ('"firing temperature"', '"质量保证期"', '"kiln', 'kiln" AND "', '"approved schedule" kiln'):
        for v in (None, vector):
            out = index.search(["ds"], query, v, limit=10)
            assert isinstance(out["rows"], list)
    assert index.search(["ds"], '"firing temperature"', None)["rows"]


def test_a_rejected_text_query_falls_back_to_vector_or_empty_with_a_mode_that_says_so(tmp_path, monkeypatch):
    index = chinese_index(tmp_path)
    real = index.table.search

    def rejecting(query=None, *args, **kwargs):
        if kwargs.get("query_type") == "fts":
            raise RuntimeError("query rejected by the index")
        return real(query, *args, **kwargs)
    monkeypatch.setattr(index.table, "search", rejecting)
    hybrid = index.search(["ds"], "kiln", KeywordEmbedder().embed(["kiln"])[0], limit=5)
    assert hybrid["mode"] == "vector" and hybrid["rows"] and hybrid["rejected"] == "RuntimeError"
    keyword = index.search(["ds"], "kiln", None, limit=5)
    assert keyword == {"mode": "none", "rows": [], "rejected": "RuntimeError"}


# IX-9: a table written before the CJK column existed opens unchanged and is re-indexed from its stored rows
def test_rebuilding_an_older_table_keeps_rows_and_labels_and_needs_no_embedder(tmp_path, monkeypatch):
    new = chunk_index._schema
    monkeypatch.setattr(chunk_index, "_schema", lambda d: new(d).remove(new(d).get_field_index(chunk_index.CJK_TEXT)))
    monkeypatch.setattr(chunk_index.ChunkIndex, "build_indexes", lambda self: None)
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    index.ingest(scope="ds", source_id="ds:source:contract", revision=REV1, units=CONTRACT, kind="document",
                 config=v1.ChunkConfig(strategy="character", size=100, overlap=0), embedder=KeywordEmbedder(),
                 labels=[{"definitionId": "ds:definition:warranty", "quote": "质量保证期为"}])
    before = sorted((r["chunk_id"], tuple(r["labels"])) for r in index.read("ds", "ds:source:contract"))
    monkeypatch.undo()
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    assert chunk_index.CJK_TEXT not in index.table.schema.names   # opening writes nothing
    assert "fts:" + chunk_index.CJK_TEXT in index.build_indexes()["built"]
    after = sorted((r["chunk_id"], tuple(r["labels"])) for r in index.read("ds", "ds:source:contract"))
    assert after == before and any(labels for _, labels in after)
    assert index.search(["ds"], "保证期", None)["rows"]
