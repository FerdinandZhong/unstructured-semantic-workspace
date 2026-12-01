"""Round 3b (27 November 2026): forms in any language are cut per field (B1), record keys follow the document's entity
(B2), and the field passages of one form are linked in batches (B3). Plan docs/plans/2026-11-26-v2-ontology-foundation.md.

Made-up forms and tables; model replies are scripted test doubles. B1 sits behind V2_FORM_FIELDS, B2 and B3 behind
V2_FOUNDATION; each test also checks the switch off.
"""
import json

import pytest

from test_key_match import keys, tables
from test_link_groups import M, Recorder, lk, reply
from test_ontology_foundation import DATA, D, H, ROUND2, SALES_PRICE, SUB, FakeMapper, write_foundation
from semantic_pipeline_v2.chunk_index import units_from_pages
from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import load_workspace

SWITCHES = (*ROUND2, "V2_FORM_FIELDS", "V2_FORM_BATCH", "V2_ZH_LINKING", "V2_ZH_PARTS", "V2_FIELD_PASSAGES")


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


def cut(text):
    return [(u["element"], u["text"]) for u in units_from_pages([{"index": 0, "markdown": text}])]


# ---------------------------------------------------------------- B1: an English form is cut per field

COLON = """# Purchase order

Purchase order no.: PO7001
Order date: 2024-11-02
**Vendor:** Northwind Cycles
Ship method: OVERSEAS - DELUXE

| Line | Product number | Description | Qty ordered | Unit price (USD) |
|---|---|---|---|---|
| 1 | AB-0001-M | Jersey, M | 350 | 38.49 |
| 2 | AB-0001-L | Jersey, L | 100 | |

Subtotal: 17,321.50 USD
Total due: 19,120.30 USD
"""

GAP = """Sales order number  SO7002
Customer account  AW0007002
Order date  2024-07-30
Ship method  CARGO TRANSPORT 5
"""


def test_b1_an_english_form_with_colon_labels_and_a_line_table_gives_one_field_passage_per_field(off, monkeypatch):
    before = cut(COLON)
    assert not any(kind == "field" for kind, _ in before)                    # off: the header is one block, as today
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    got = cut(COLON)
    fields = [text for kind, text in got if kind == "field"]
    assert fields[:4] == ["Purchase order no.: PO7001", "Order date: 2024-11-02", "Vendor: Northwind Cycles",
                          "Ship method: OVERSEAS - DELUXE"]
    assert ["Product number: AB-0001-M", "Description: Jersey, M", "Qty ordered: 350", "Unit price (USD): 38.49"] == fields[4:8]
    assert "Unit price (USD): " not in "\n".join(fields[8:])                   # an empty cell is no field
    assert fields[-2:] == ["Subtotal: 17,321.50 USD", "Total due: 19,120.30 USD"]
    assert ("text", "## Purchase order · Row 1: AB-0001-M | Jersey, M") in got   # each row has a heading: its context


def test_b1_a_form_in_label_and_two_spaces_is_cut_the_same_way(off, monkeypatch):
    assert not any(kind == "field" for kind, _ in cut(GAP))
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    assert [text for kind, text in cut(GAP) if kind == "field"] == [
        "Sales order number: SO7002", "Customer account: AW0007002", "Order date: 2024-07-30", "Ship method: CARGO TRANSPORT 5"]


@pytest.mark.parametrize("text", [
    "The Seller delivers  the goods on time.\nThe Buyer pays  each invoice in full.\nBoth parties sign  this order today.",
    "Note: the buyer pays each invoice within thirty days.\nThe seller delivers the goods.",
    "1. Goods: 1 unit.\n2. Price: 2,039.994 USD.\n3. Delivery: 2022-07-12."])
def test_b1_prose_with_a_colon_or_a_double_space_stays_prose(off, monkeypatch, text):
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    assert not any(kind == "field" for kind, _ in cut(text))


def test_b1_a_chinese_form_is_cut_as_before_and_numbered_clauses_after_an_english_header_stay_clauses(off, monkeypatch):
    zh = "采购订单号：PO418\n供应商编号：TRIKES0001\n订单日期：2024年8月3日\n\n| 序号 | 产品 | 数量 |\n|---|---|---|\n| 1 | 轮胎 | 550 |"
    monkeypatch.setenv("V2_ZH_LINKING", "1")
    plain = cut(zh)
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    assert cut(zh) == plain
    en = ("Sales order: SO7003\nCustomer account: AW0007003\nOrder date: 2022-06-30\n\n"
          "1. Goods. The Seller sells 1 unit.\n\n2. Price. The total due is 4,594.0664 USD.")
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    got = units_from_pages([{"index": 0, "markdown": en}])
    assert [u["element"] for u in got[:3]] == ["field"] * 3
    assert [u.get("clause") for u in got[3:]] == [True, True]


# ---------------------------------------------------------------- B2: record keys follow the document's entity

NAME, CUSTOMER = M + "Production_Product/Name", M + "Sales_Customer/AccountNumber"
HEADER = "Sales order: SO71774"


def run(ws, folder, texts, ids, decide, foundation=None, kind=None):
    rows = [{"chunk_id": f"c{n}", "source_id": "src:form", "source_revision": "a" * 64, "start_offset": n * 100,
             "end_offset": n * 100 + len(t), "page": 0, "text": t, "speaker": None, "element_kind": kind}
            for n, t in enumerate(texts)]
    chat = Recorder(decide)
    links = build_links(ws, rows, FakeMapper(ws, ids), Interpreter(chat), EntityKeys(ws, folder), title="Form",
                        source_kind="document", foundation=foundation)
    return links, chat


def one_each(pairs):
    """The model links each passage to the definition whose value it writes; a batch gets one entry per passage."""
    def links(text):
        return [lk(i, v) for i, v in pairs if v in text][:3]

    def decide(d):
        if "passages" in d:
            return json.dumps({"passages": [{"id": p["id"], "interpretation": "A field.", "links": links(p["passage"])}
                                            for p in d["passages"]]})
        return reply(*links(d["passage"]))
    return decide


def table_keys(link, table):
    return [k for k in link["entity_keys"] if k["key"].startswith(table + ".")]


def test_b2_a_line_field_inherits_the_order_key_and_an_unrelated_field_does_not(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    f = write_foundation(tmp_path / "f")
    texts = [HEADER, "Unit price: 356.898", "Product: Road Frame"]
    decide = one_each([(SALES_PRICE, "356.898"), (NAME, "Road Frame")])
    plain, _ = run(mfg, tables(tmp_path, DATA), texts, [SALES_PRICE, NAME], decide)
    assert table_keys(next(k for k in plain if k["definition_id"] == NAME), "Sales_SalesOrderHeader")   # off: as today
    got, _ = run(mfg, tables(tmp_path, DATA), texts, [SALES_PRICE, NAME], decide, foundation=f)
    price, name = (next(k for k in got if k["definition_id"] == i) for i in (SALES_PRICE, NAME))
    assert table_keys(price, "Sales_SalesOrderHeader") == [{"key": "Sales_SalesOrderHeader.SalesOrderID=71774",
                                                            "how": "inherited", "note": table_keys(price, "Sales_SalesOrderHeader")[0]["note"]}]
    assert not table_keys(name, "Sales_SalesOrderHeader")                    # a product is no field of the order or a line


def test_b2_the_header_key_reaches_lines_when_the_document_also_names_another_order(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    f = write_foundation(tmp_path / "f")
    texts = [HEADER, "Replaces sales order SO61210.", "Subtotal: 713.796", "Unit price: 356.898"]
    decide = one_each([(SUB, "713.796"), (SALES_PRICE, "356.898")])
    plain, _ = run(mfg, tables(tmp_path, DATA), texts, [SUB, SALES_PRICE], decide)
    assert not any(table_keys(k, "Sales_SalesOrderHeader") for k in plain if k["definition_id"])   # off: two keys, none
    got, _ = run(mfg, tables(tmp_path, DATA), texts, [SUB, SALES_PRICE], decide, foundation=f)
    for ident in (SUB, SALES_PRICE):
        link = next(k for k in got if k["definition_id"] == ident)
        assert [k["key"] for k in table_keys(link, "Sales_SalesOrderHeader")] == ["Sales_SalesOrderHeader.SalesOrderID=71774"]
        assert table_keys(link, "Sales_SalesOrderHeader")[0]["how"] == "inherited"


def test_b2_a_header_that_names_no_row_gives_no_key(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    f = write_foundation(tmp_path / "f")
    texts = ["Sales order: SO99999", "Unit price: 356.898"]
    got, _ = run(mfg, tables(tmp_path, DATA), texts, [SALES_PRICE], one_each([(SALES_PRICE, "356.898")]), foundation=f)
    assert not any(table_keys(k, "Sales_SalesOrderHeader") for k in got)


# ---------------------------------------------------------------- B3: the field passages of one form in batches

FORM = [HEADER, "Customer account: AW00029847", "Subtotal: 713.796", "Unit price: 356.898", "Product: Road Frame",
        "Due date: 2024-06-10"]
PAIRS = [(CUSTOMER, "AW00029847"), (SUB, "713.796"), (SALES_PRICE, "356.898"), (NAME, "Road Frame"),
         (H + "DueDate", "2024-06-10")]
IDS = [i for i, _ in PAIRS]


def batches(chat):
    return [json.loads(u) for _, u in chat.calls if "passages" in json.loads(u)]


def stated(links):
    return sorted((k["definition_id"], k["stated_value"]) for k in links if k["definition_id"])


def test_b3_a_form_of_one_entity_is_linked_in_batches_with_the_same_links(off, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    data = tables(tmp_path, DATA)
    monkeypatch.setenv("V2_FORM_BATCH", "1")
    single, chat1 = run(mfg, data, FORM, IDS, one_each(PAIRS), foundation=f, kind="field")
    assert not batches(chat1) and len(chat1.calls) == len(FORM)               # no batching: one call per passage
    monkeypatch.setenv("V2_FORM_BATCH", "4")
    got, chat = run(mfg, data, FORM, IDS, one_each(PAIRS), foundation=f, kind="field")
    assert [len(b["passages"]) for b in batches(chat)] == [4, 2] and len(chat.calls) == 2
    assert stated(got) == stated(single) == sorted(PAIRS)
    offered = {c["id"] for c in batches(chat)[0]["candidates"]}
    assert set(IDS) <= offered and offered == {f"{M}{x.replace('.', '/')}" for x in f.offered_fields("SalesOrder")} & offered
    assert all("+batch-v1:4" in k["method"] for k in got if k["definition_id"])
    plain, chat_off = run(mfg, data, FORM, IDS, one_each(PAIRS), kind="field")   # no foundation: never a batch
    assert not batches(chat_off)


def test_b3_a_value_the_batch_gives_to_another_passage_is_withdrawn(off, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "8")

    def crossed(d):   # the first field passage is given the subtotal of the second
        out = json.loads(one_each(PAIRS)(d))
        out["passages"][0]["links"] = [lk(SUB, "713.796")]
        return json.dumps(out)
    got, _ = run(mfg, tables(tmp_path, DATA), FORM, IDS, crossed, foundation=f, kind="field")
    first = [k for k in got if k["chunk_id"] == "c0"]
    assert not any(k["definition_id"] for k in first)
    assert first[0]["notes"]["withdrawn"][0]["rule"] == "batch_value_not_in_passage"
    assert ("713.796" in [k["stated_value"] for k in got if k["chunk_id"] == "c2" and k["definition_id"] == SUB])


def test_b3_a_passage_the_batch_reply_leaves_out_is_asked_alone(off, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "8")

    def short(d):
        out = json.loads(one_each(PAIRS)(d))
        if "passages" in out:
            out["passages"] = out["passages"][:-1]
        return json.dumps(out)
    got, chat = run(mfg, tables(tmp_path, DATA), FORM, IDS, short, foundation=f, kind="field")
    assert len(chat.calls) == 2 and stated(got) == sorted(PAIRS)


def test_b3_the_links_of_one_batch_are_verified_in_one_call_and_a_no_still_flags_its_link(off, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "8")
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    base = one_each(PAIRS)

    def decide(d):
        if "claims" in d:   # the subtotal claim is refused
            return json.dumps({"answers": [{"id": c["id"], "answer": "no" if c["claim"]["value"] == "713.796" else "yes",
                                            "reason": "r"} for c in d["claims"]]})
        if "claim" in d:
            return json.dumps({"answer": "no" if d["claim"]["value"] == "713.796" else "yes", "reason": "r"})
        return base(d)
    got, chat = run(mfg, tables(tmp_path, DATA), FORM, IDS, decide, foundation=f, kind="field")
    claims = [json.loads(u) for _, u in chat.calls if "claims" in json.loads(u)]
    assert [len(c["claims"]) for c in claims] == [len(PAIRS)] and not any("claim" in json.loads(u) for _, u in chat.calls)
    assert len(chat.calls) == 3          # one batch, one check, and the label pass for the header the model left unlinked
    sub = next(k for k in got if k["definition_id"] == SUB)
    assert sub["notes"]["verify"] == "no" and sub["notes"]["flag"][-1]["rule"] == "verify"
    assert all(k["notes"]["verify"] == "yes" for k in got if k["definition_id"] not in (None, SUB))
    monkeypatch.setenv("V2_FORM_BATCH", "1")                                    # one by one: one check per link
    single, chat1 = run(mfg, tables(tmp_path, DATA), FORM, IDS, decide, foundation=f, kind="field")
    assert sum("claim" in json.loads(u) for _, u in chat1.calls) == len(PAIRS) and len(chat1.calls) == len(FORM) + len(PAIRS) + 1
    assert [(k["definition_id"], k["notes"].get("verify"), [x["rule"] for x in k["notes"].get("flag", [])])
            for k in single] == [(k["definition_id"], k["notes"].get("verify"), [x["rule"] for x in k["notes"].get("flag", [])])
                                 for k in got]


def test_b3_a_change_row_with_a_before_and_an_after_value_is_never_batched(off, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "8")
    change = "变更前: 应付总额：100.00美元 | 变更后: 应付总额：110.00美元"
    _, chat = run(mfg, tables(tmp_path, DATA), FORM + [change], IDS + [H + "TotalDue"], one_each(PAIRS), foundation=f,
                  kind="field")
    assert [len(b["passages"]) for b in batches(chat)] == [len(FORM)]
    assert any(json.loads(u).get("passage") == change for _, u in chat.calls)   # asked alone, as today
