"""Concept search (plan 2026-11-26-v2-5-concept-search): the descriptor table and `search_descriptors` (L0, L1), the
closure and the sufficiency rules (L4, L5), and the concept-aware passage search (L2). Acceptance cases CS-3 to CS-10.

The vectors here are 4-dimensional mechanical test vectors from a word list, not model embeddings. The model, the
catalog and the passages are small synthetic fixtures written for these tests."""

import json

import pytest

from multimedia_rag import chunking as v1
from semantic_pipeline_v2 import chunk_index, concept_search as cs
from test_chunk_index import REV1, SPACE

DS, PREFIX = "ds", "ds:definition:m/"
MODEL_SOURCE = "ds:source:model"


class MeaningEmbedder:
    """A word list per axis: texts that share an axis word point the same way. Paraphrases are listed together, so the
    meaning leg can find a text that shares no word with the query. Deterministic and offline."""
    AXES = (("revenue", "money taken", "selling", "销售额"), ("order date", "订单日期", "ordered on"),
            ("warranty", "guarantee", "保证期"), ("subtotal", "order total", "amount"))

    def embed(self, texts):
        out = []
        for t in texts:
            t = t.lower()
            out.append([float(sum(t.count(w) for w in words)) + 0.01 for words in self.AXES])
        return out


def helios(**data):
    return [{"vendor_name": "HELIOS", "data": json.dumps(data)}]


def record(kind, local, label, synonyms=(), definition="", role=None, values=None, **extension):
    meta = {"name": local.rsplit("/", 1)[-1], "custom_extensions": helios(**extension)}
    if kind == "relationship":
        meta.update(extension)
    return {"source_id": f"m/{kind}/{local}", "revision": "r1", "definition": definition,
            "expression": [{"dialect": "ANSI_SQL", "expression": "SUM(Lines.LineTotal)"}] if kind == "metric" else None,
            "source_metadata": meta, "input_tables": [extension.get("dataset")] if kind == "metric" else None,
            "semantics": {"label": label, "synonyms": list(synonyms), "examples": [], "role": role, "concept": None,
                          "unit": None, "values": values}}


def model_records():
    return [
        record("metric", "line_revenue", "Sales line revenue", ["sales revenue"], "Sum of line totals of sales orders.",
               dataset="Lines", time_field="Orders.OrderDate", required_filters={"Batch": "single_value"}),
        record("metric", "order_total", "Order total", ["order amount"], "Total due of one order.", dataset="Orders",
               time_field="OrderDate", required_filters={}),
        record("metric", "order_subtotal", "Order subtotal", ["order amount"], "Subtotal of one order.", dataset="Orders",
               time_field="OrderDate", required_filters={}),
        record("field", "Orders/OrderDate", "Order date", [], "Date the order was placed.", role="time"),
        record("field", "Lines/Batch", "Batch", [], "Source batch.", role="audit"),
        record("field", "Orders/OrderID", "Order ID", [], "Key of one order.", role="identifier"),
        record("field", "Lines/OrderID", "Order ID", [], "Order of the line.", role="identifier"),
        record("field", "Lines/Channel", "Channel", ["sales channel"], "Channel of the sale.", role="dimension",
               values={"W": "web", "S": "store"}),
        {"source_id": "m/relationship/Lines_to_Orders", "revision": "r1", "definition": "Lines to Orders", "expression": None,
         "input_tables": None, "semantics": {"label": None, "synonyms": [], "examples": [], "role": None, "concept": None,
                                             "unit": None, "values": None},
         "source_metadata": {"name": "Lines_to_Orders", "from": "Lines", "to": "Orders", "from_columns": ["OrderID"],
                             "to_columns": ["OrderID"]}},
    ]


ONTOLOGY = {
    "ontology": {"ai_context": {
        "concept_synonyms": {"Order": ["order", "订单"], "Contract": ["contract", "合同"]},
        "relationship_synonyms": {"Order.order_date": ["order date", "下单日期"],
                                  "Contract.warranty_period": ["warranty period", "质量保证期", "质保期"]},
        "value_synonyms": {}},
        "ontology": [
            {"concept": "Order", "type": "EntityType", "description": "A sales order.",
             "relationships": [{"name": "order_date", "roles": [{"concept": "Date"}],
                                "verbalizes": ["{Order} was placed on {Date}"]}]},
            {"concept": "Contract", "type": "EntityType", "description": "A signed contract.",
             "relationships": [{"name": "warranty_period", "roles": [{"concept": "MonthCount"}],
                                "verbalizes": ["{Contract} has warranty period {MonthCount}"]}]},
            {"concept": "MonthCount", "type": "ValueType", "description": "A period in months.", "extends": ["Integer"]}]},
    "mapping": {"concept_mappings": [{"concept": "Order", "link_mappings": [{"children": [
        {"relationship": "order_date", "object_mapping": {"expression": "Orders.OrderDate"}}]}]}]},
    "coverage": {"warranty": ["Contract.warranty_period"]},
}

CATALOG = [
    {"id": "warranty", "label": "Warranty period", "synonyms": ["warranty duration"], "definition": "How long the seller guarantees quality.",
     "status": "corrected", "links": [], "evidence": {"chunks": ["c1"], "refs": [{"chunkId": "c1", "sourceId": "ds:source:contract-a"}]}},
    {"id": "secret_term", "label": "Penalty rate", "synonyms": [], "definition": "Rate charged for late delivery.",
     "status": "corrected", "links": [], "evidence": {"chunks": ["c9"], "refs": [{"chunkId": "c9", "sourceId": "ds:source:withheld"}]}},
]


def rows(**extra):
    return cs.descriptor_rows(DS, records=model_records(), model_source=MODEL_SOURCE, catalog=CATALOG, ontology=ONTOLOGY,
                              values={PREFIX + "field/Lines/Channel": ["W", "S"]}, **extra)


@pytest.fixture
def index(tmp_path):
    built = cs.DescriptorIndex(tmp_path, SPACE)
    built.build(rows(), MeaningEmbedder())
    return built


def search(index, question, vector=None, **options):
    vector = vector or MeaningEmbedder().embed([question])[0]
    return cs.search_descriptors(index, question, [DS], vector=vector, **options)["candidates"]


def resolves(candidate):
    return {candidate["id"], *candidate["resolves_to"]}


# L0: one row per metric, field, listed value, catalog concept, entity type, relationship and value type
def test_descriptor_rows_cover_every_kind_with_status_and_no_sql_in_the_searchable_text():
    got = rows()
    kinds = {r["kind"] for r in got}
    assert kinds == {"metric", "field", "value", "concept", "entity", "relationship", "value_type"}
    assert all(r["status"] == cs.REFERENCE for r in got if r["kind"] in ("entity", "relationship", "value_type"))
    assert all("SUM(" not in r["text"] + (r["text_cjk"] or "") for r in got)
    audit = [r for r in got if r["id"] == PREFIX + "field/Lines/Batch"]
    assert audit and audit[0]["status"] == "audit"
    warranty = next(r for r in got if r["id"] == "ds:ontology:Contract.warranty_period")
    assert "ds:concept:warranty" in warranty["resolves_to"] and "质保期" in warranty["text_cjk"]


# CS-3
def test_a_paraphrase_that_shares_no_word_is_found_by_the_meaning_leg(index):
    found = search(index, "money taken from selling")
    top = found[0]
    assert top["id"] == PREFIX + "metric/line_revenue"
    assert "meaning" in top["legs"] and "keyword" not in top["legs"]


# CS-4
def test_a_chinese_question_finds_an_english_labelled_definition(index):
    found = search(index, "订单日期是哪天")
    assert any(PREFIX + "field/Orders/OrderDate" in resolves(c) for c in found[:3])
    # an ontology Chinese synonym resolves to the English-labelled field through the keyword leg
    found = search(index, "下单日期")
    assert any(PREFIX + "field/Orders/OrderDate" in resolves(c) and "keyword" in c["legs"] for c in found[:3])


# CS-8
def test_two_close_definitions_for_one_slot_ask_with_both_real_labels_and_no_query(index):
    found = search(index, "order amount")
    decision = cs.decide(found)
    assert decision["action"] == "clarify"
    assert set(decision["options"]) == {"Order total", "Order subtotal"}
    assert "plan" not in decision and "query" not in decision


# CS-9
def test_a_thing_the_data_does_not_hold_abstains_with_the_reason(index):
    unlike = [-1.0, -1.0, -1.0, -1.0]     # a meaning unlike every descriptor (mechanical vector)
    decision = cs.decide(search(index, "carbon emissions of the fleet", vector=unlike))
    assert decision["action"] == "abstain" and decision["reason"]


def test_a_clear_question_proceeds(index):
    decision = cs.decide(search(index, "sales line revenue"))
    assert decision["action"] == "proceed" and decision["chosen"]["id"] == PREFIX + "metric/line_revenue"


# CS-10 (descriptors): a concept written from a withheld source, and every model row when the model is withheld
def test_a_withheld_source_hides_its_descriptors_in_every_leg(index):
    for legs_question in ("penalty rate", "Penalty rate charged for late delivery"):
        found = search(index, legs_question, exclude_sources=["ds:source:withheld"], limit=50)
        assert "ds:concept:secret_term" not in {c["id"] for c in found}
    assert "ds:concept:secret_term" in {c["id"] for c in search(index, "penalty rate", limit=50)}
    found = search(index, "channel web", exclude_sources=[MODEL_SOURCE], limit=50)
    assert not [c for c in found if c["kind"] in ("metric", "field", "value")]
    assert cs.search_descriptors(index, "sales line revenue", ["other"])["candidates"] == []


# L4 closure
def test_closure_adds_date_field_required_filters_join_keys_and_mapped_fields():
    model = cs.model_graph(DS, model_records())
    revenue = next(r for r in rows() if r["id"] == PREFIX + "metric/line_revenue")
    channel = next(r for r in rows() if r["id"] == PREFIX + "field/Lines/Channel")
    order_date = next(r for r in rows() if r["id"] == PREFIX + "field/Orders/OrderDate")
    out = cs.closure([revenue, order_date, channel], model)
    added = {a["id"]: a["why"] for a in out["added"]}
    assert added[PREFIX + "field/Orders/OrderDate"] == "date field"
    assert added[PREFIX + "field/Lines/Batch"] == "required filter"
    assert PREFIX + "field/Lines/OrderID" in added and PREFIX + "field/Orders/OrderID" in added   # the declared join
    relationship = next(r for r in rows() if r["id"] == "ds:ontology:Order.order_date")
    out = cs.closure([relationship], model)
    assert {a["id"] for a in out["added"]} >= {PREFIX + "field/Orders/OrderDate", "ds:ontology:Order"}
    broken = {**revenue, "id": PREFIX + "metric/broken", "depends_on": [PREFIX + "field/Nowhere/Date"]}
    out = cs.closure([broken], model)
    assert out["missing"] == [PREFIX + "field/Nowhere/Date"]
    assert cs.decide([{**broken, "similarity": 0.99, "legs": {"keyword": 1}, "score": 1}], closure=out)["action"] == "abstain"


# rebuild from stored inputs: no OCR, no linking, no embedding call
def test_the_descriptor_table_rebuilds_from_stored_inputs_without_ocr_or_linking(tmp_path, monkeypatch):
    from semantic_pipeline_v2 import interpreter, ocr

    def refuse(*args, **kwargs):
        raise AssertionError("OCR or linking was called")
    monkeypatch.setattr(ocr, "configuration", refuse)
    monkeypatch.setattr(interpreter.Interpreter, "__init__", refuse)
    first, second = rows(), rows()
    assert first == second
    index = cs.DescriptorIndex(tmp_path, SPACE)
    index.build(first, MeaningEmbedder())
    before = sorted((r["id"], tuple(r["vector"])) for r in index.table.to_arrow().to_pylist())

    class Refusing:
        def embed(self, texts):
            raise AssertionError("embedding was called")
    out = cs.DescriptorIndex(tmp_path, SPACE).rebuild(Refusing())
    after = sorted((r["id"], tuple(r["vector"])) for r in cs.DescriptorIndex(tmp_path, SPACE).table.to_arrow().to_pylist())
    assert after == before and out["rows"] == len(first)


# ---------------------------------------------------------------- L2: passages

PASSAGES = {
    "ds:source:contract-a": "## 十五、质量保证期\n\n质量保证期为十二个月。",
    "ds:source:contract-b": "Warranty period: twelve months from delivery.",
    "ds:source:contract-c": "The warranty period runs for 24 months after acceptance.",
    "ds:source:contract-d": "The seller guarantees quality for a warranty duration of 18 months.",
    "ds:source:contract-e": "Payment is due within 30 days of the invoice.",
    "ds:source:withheld": "Penalty rate and warranty period of the withheld contract.",
}


def passage_index(tmp_path, links, concepts=CATALOG, **options):
    index = chunk_index.ChunkIndex(tmp_path / "chunks", SPACE)
    for source, text in PASSAGES.items():
        index.ingest(scope=DS, source_id=source, revision=REV1, units=[{"text": text}], kind="document",
                     config=v1.ChunkConfig(strategy="character", size=400, overlap=0), embedder=MeaningEmbedder())
    ids = {r["source_id"]: r["chunk_id"] for r in index.table.to_arrow().to_pylist()}
    links = [{**k, "chunk_id": ids[k["source_id"]], "dataset": DS} for k in links]
    concepts = [{**c, "evidence": {"chunks": [ids[r["sourceId"]] for r in c["evidence"]["refs"]],
                                   "refs": [{**r, "chunkId": ids[r["sourceId"]]} for r in c["evidence"]["refs"]]}}
                for c in concepts]
    labels = cs.passage_labels(DS, links, concepts)
    index.set_labels(labels, cs.label_texts(labels, rows()) if options.get("label_text") else None)
    return index, ids


def warranty_descriptor():
    return next(r for r in rows() if r["id"] == "ds:concept:warranty")


def concept_search(index, words, **options):
    vector = MeaningEmbedder().embed([words])[0]
    return index.search_concept([warranty_descriptor()], words, [DS], vector=vector, **options)["rows"]


# CS-5
def test_a_concept_with_linked_passages_in_three_documents_returns_all_three_with_the_leg(tmp_path):
    three = [{**CATALOG[0], "evidence": {"refs": [{"sourceId": s} for s in (
        "ds:source:contract-a", "ds:source:contract-b", "ds:source:contract-c")]}}]
    link = {"definition_id": PREFIX + "metric/order_total", "relation": "states_value_of", "status": "proposed",
            "source_id": "ds:source:contract-e"}
    index, ids = passage_index(tmp_path, [link], concepts=three)
    got = {r["source_id"]: r for r in concept_search(index, "warranty")}
    for source in ("ds:source:contract-a", "ds:source:contract-b", "ds:source:contract-c"):
        assert "label" in got[source]["legs"], source
    total = next(r for r in rows() if r["id"] == PREFIX + "metric/order_total")     # an Output A link labels its passage
    got = {r["source_id"]: r for r in index.search_concept([total], "zzz", [DS])["rows"]}
    assert "label" in got["ds:source:contract-e"]["legs"]


# CS-6
def test_an_unlinked_passage_worded_with_a_synonym_is_found_by_the_synonym_text_leg(tmp_path):
    index, ids = passage_index(tmp_path, [])
    got = {r["source_id"]: r for r in index.search_concept([warranty_descriptor()], "warranty period", [DS])["rows"]}
    assert "ds:source:contract-d" in got and "synonyms" in got["ds:source:contract-d"]["legs"]
    assert "label" not in got["ds:source:contract-d"]["legs"]


# CS-7
def test_a_rejected_link_is_never_a_label_or_a_boost(tmp_path):
    rejected = {"definition_id": PREFIX + "metric/order_total", "relation": "states_value_of", "status": "rejected",
                "source_id": "ds:source:contract-e"}
    labels = cs.passage_labels(DS, [{**rejected, "chunk_id": "c5", "dataset": DS}], [])
    assert labels == {}
    assert cs.approved_link_counts(DS, [{**rejected, "chunk_id": "c5", "dataset": DS}]) == {}
    index, ids = passage_index(tmp_path, [rejected])
    total = next(r for r in rows() if r["id"] == PREFIX + "metric/order_total")
    out = index.search_concept([total], "zzz", [DS])["rows"]
    assert not [r for r in out if "label" in r["legs"]]


# CS-10 (passages): no passage of a withheld source in any leg, the label leg included
def test_a_withheld_source_returns_no_passage_in_any_leg(tmp_path):
    concepts = [{**CATALOG[0], "evidence": {"refs": [{"sourceId": "ds:source:withheld"}]}}]
    index, ids = passage_index(tmp_path, [], concepts=concepts, label_text=True)
    got = concept_search(index, "warranty period", exclude_sources=["ds:source:withheld"], limit=20)
    assert got and all(r["source_id"] != "ds:source:withheld" for r in got)
    assert any(r["source_id"] == "ds:source:withheld" for r in concept_search(index, "warranty period", limit=20))


# L2 (c): approved concept names written into a searchable column of labelled passages
def test_label_text_makes_a_labelled_passage_findable_by_a_concept_synonym_it_does_not_contain(tmp_path):
    concepts = [{**CATALOG[0], "evidence": {"refs": [{"sourceId": "ds:source:contract-a"}]}}]
    index, ids = passage_index(tmp_path, [], concepts=concepts, label_text=True)
    rows_ = index.search(["ds"], "warranty duration", None, limit=10)["rows"]
    assert "ds:source:contract-a" not in {r["source_id"] for r in rows_}      # the plain text search does not see it
    got = {r["source_id"]: r for r in index.search_concept([warranty_descriptor()], "warranty duration", [DS],
                                                           label_text=True)["rows"]}
    assert "ds:source:contract-a" in got
    assert chunk_index.LABEL_TEXT not in index.read(DS, "ds:source:contract-a")[0]


# L2 (f): surface forms seen in approved links, proposed to a reviewer only
def test_synonym_proposals_list_new_surface_forms_and_change_nothing():
    links = [{"dataset": DS, "definition_id": PREFIX + "field/Orders/OrderDate", "relation": "states_value_of",
              "status": "proposed", "chunk_id": "c1", "source_id": "s"},
             {"dataset": DS, "definition_id": PREFIX + "field/Orders/OrderDate", "relation": "states_value_of",
              "status": "rejected", "chunk_id": "c2", "source_id": "s"}]
    texts = {"c1": "Date of purchase: 2024-01-03", "c2": "Bogus label: 2024-01-03"}
    before = rows()
    out = cs.synonym_proposals(links, texts, before)
    assert [(p["descriptor"], p["surface"]) for p in out] == [(PREFIX + "field/Orders/OrderDate", "Date of purchase")]
    assert rows() == before


def test_a_build_without_an_embedder_keeps_the_rows_and_the_keyword_leg_finds_them(tmp_path):
    built = cs.DescriptorIndex(tmp_path, SPACE)
    assert built.build(rows())["status"] == "not embedded: no embedder"
    found = cs.search_descriptors(built, "order total", [DS])
    assert found["mode"] == "keyword" and found["candidates"][0]["id"] == PREFIX + "metric/order_total", found
