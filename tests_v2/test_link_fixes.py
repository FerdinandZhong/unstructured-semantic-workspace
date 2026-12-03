"""Task P1 (3 December 2026): first improvement batch for the linking pipeline, cases P1-1 to P1-14.

One switch, V2_LINK_FIXES, off by default. Each fix extends a mechanism that has its own switch (the form cut of
V2_FORM_FIELDS and V2_ZH_LINKING, the change rows of V2_AMENDMENTS, the header key of V2_RECORD_KEYS) and acts only where
that mechanism is on, so every test sets those switches first. Made-up forms and tables; model replies are scripted test
doubles. With V2_LINK_FIXES off, passages, chunk ids, links and keys are those of before the change (P1-13).
"""
from hashlib import sha256
import json

import pytest

from multimedia_rag.chunking import ChunkConfig
from test_key_match import build, keys, only, tables
from test_link_groups import M, Recorder, lk, reply
from test_ontology_foundation import DATA, FakeMapper, write_foundation
from test_round3b_forms import COLON, GAP, SWITCHES, cut, one_each, run
from test_round3c import KV
from test_round3d import FORM, P, ROWS
from semantic_pipeline_v2.chunk_index import chunk_units, units_from_pages
from semantic_pipeline_v2.evidence_links import EntityKeys, build_links, to_jsonl
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import load_workspace

HOSTS = ("V2_FORM_FIELDS", "V2_AMENDMENTS", "V2_ZH_LINKING")
QTY = M + "Sales_SalesOrderDetail/OrderQty"


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def hosts(monkeypatch):
    """The switches of the mechanisms the fixes extend are on; V2_LINK_FIXES is off."""
    for name in (*SWITCHES, "V2_LINK_FIXES"):
        monkeypatch.delenv(name, raising=False)
    for name in HOSTS:
        monkeypatch.setenv(name, "1")


@pytest.fixture
def fixes(hosts, monkeypatch):
    monkeypatch.setenv("V2_LINK_FIXES", "1")


def fields(text):
    return [t for kind, t in cut(text) if kind == "field"]


def passages(text):
    """The passages of one page of markdown, as stored: one row per chunk."""
    chunks = chunk_units(units_from_pages([{"index": 0, "markdown": text}]), ChunkConfig(),
                         document_id="src:doc@" + "a" * 64, name="doc", kind="document")
    return [{"chunk_id": c["id"], "source_id": "src:doc", "source_revision": "a" * 64, "start_offset": c["start"],
             "end_offset": c["end"], "page": c["page"], "text": c["text"], "speaker": None,
             "element_kind": c["element_kind"]} for c in chunks]


# ---------------------------------------------------------------- 2a: the row-counter rule

QTY_TABLE = """| Product number | Description | Qty | Unit price |
|---|---|---|---|
| AB-0001-M | Jersey, M | 4 | 38.49 |
| AB-0001-L | Jersey, L | 12 | 8.99 |
"""
COUNTED = """| No. | Product number | Qty | Unit price |
|---|---|---|---|
| 1 | AB-0001-M | 4 | 38.49 |
| 2 | AB-0001-L | 12 | 8.99 |
| 3 | AB-0002-S | 7 | 5.00 |
"""


def test_p1_1_a_quantity_column_of_small_integers_that_is_not_first_is_kept(fixes):
    got = fields(QTY_TABLE)
    assert "Qty: 4" in got and "Qty: 12" in got
    first = QTY_TABLE.replace("| Product number | Description | Qty |", "| Qty | Product number | Description |") \
        .replace("| AB-0001-M | Jersey, M | 4 |", "| 4 | AB-0001-M | Jersey, M |") \
        .replace("| AB-0001-L | Jersey, L | 12 |", "| 12 | AB-0001-L | Jersey, L |")
    assert "Qty: 4" in fields(first)                    # a first column that does not count 1, 2, 3 is no counter


def test_p1_2_a_first_column_that_counts_1_2_3_is_removed_as_today(fixes):
    got = fields(COUNTED)
    assert not [f for f in got if f.startswith("No.")]
    assert [f for f in got if f.startswith("Qty")] == ["Qty: 4", "Qty: 12", "Qty: 7"]


# ---------------------------------------------------------------- 2b, 2c: stacked header rows and totals rows

STACKED = """| Order no. | Order date | Customer no. |
|---|---|---|
| SO7001 | 2024-11-02 | 5550 |
| Freight | Due date | Payment days |
| 120.00 | 2024-11-20 | 30 |
"""
TOTALS = """| No. | Product number | Qty | Unit price | Line total |
|---|---|---|---|---|
| 1 | AB-0001-M | 4 | 10.00 | 40.00 |
| 2 | AB-0001-L | 2 | 5.00 | 10.00 |
| | | Subtotal | Tax | Total due |
| | | 50.00 | 3.50 | 53.50 |
"""


def test_p1_3_each_value_of_a_stacked_table_gets_the_label_of_its_own_label_row(fixes):
    assert fields(STACKED) == ["Order no.: SO7001", "Order date: 2024-11-02", "Customer no.: 5550",
                               "Freight: 120.00", "Due date: 2024-11-20", "Payment days: 30"]


def test_p1_4_totals_at_the_foot_of_a_line_table_get_their_own_labels(fixes):
    got = fields(TOTALS)
    assert got[-3:] == ["Subtotal: 50.00", "Tax: 3.50", "Total due: 53.50"]
    assert got[:8] == ["Product number: AB-0001-M", "Qty: 4", "Unit price: 10.00", "Line total: 40.00",
                       "Product number: AB-0001-L", "Qty: 2", "Unit price: 5.00", "Line total: 10.00"]
    assert len(got) == 11                               # no "Qty: Subtotal", no "Qty: 50.00", no counter cell


def test_p1_3_a_text_row_in_a_table_of_text_columns_stays_a_data_row(fixes, monkeypatch):
    table = ("| Product | Colour | Size |\n|---|---|---|\n| Jersey | Red | Large |\n| Cap | Blue | Small |\n"
             "| Sock | Black | 42 |\n")
    got = fields(table)
    monkeypatch.delenv("V2_LINK_FIXES")
    assert got == fields(table)                         # no column held a number above the text row: no new header


# ---------------------------------------------------------------- 2d, 2e: a label and its value in one cell or line

CELLS = """| **Order no.** SO7001 | **Order date** 2024-11-02 |
|---|---|
| **Customer** Acme Bikes | |
| **Ship method:** Air freight | **Payment terms** Net 30 |
"""
TWO_BOLD = """Purchase order no.: PO7001
Order date: 2024-11-02
**Vendor:** Northwind Cycles **Ship method:** OVERSEAS - DELUXE
Subtotal: 17,321.50 USD
"""


def test_p1_5_a_table_of_label_and_value_cells_gives_one_field_per_cell(fixes):
    assert cut(CELLS) == [("field", "Order no.: SO7001"), ("field", "Order date: 2024-11-02"),
                          ("field", "Customer: Acme Bikes"), ("field", "Ship method: Air freight"),
                          ("field", "Payment terms: Net 30")]
    prose = CELLS.replace("**Customer** Acme Bikes", "Deliver to the **north** gate")
    assert ("field", "Order no.: SO7001") not in cut(prose)   # one cell of free text: the table is cut as today


def test_p1_6_a_line_with_two_bold_labels_gives_two_fields(fixes, monkeypatch):
    assert fields(TWO_BOLD) == ["Purchase order no.: PO7001", "Order date: 2024-11-02", "Vendor: Northwind Cycles",
                                "Ship method: OVERSEAS - DELUXE", "Subtotal: 17,321.50 USD"]
    plain = TWO_BOLD.replace("**Vendor:**", "**Vendor**").replace("**Ship method:**", "**Ship method**")
    got = fields(plain)                                     # no colon after a bold label: no split, as today
    monkeypatch.delenv("V2_LINK_FIXES")
    assert got == fields(plain)


# ---------------------------------------------------------------- 1a: lists and label lines

BRACKETS = "The parties agree:\n1) The goods go to the Leeds depot\n2) Packing is by pallet\n3) Invoices go to the head office"
ZH_DOTS = "1. 交货地点改为上海仓库\n2. 包装方式为托盘\n3. 发票寄送至总部"
BULLETS = "• Delivery to the Leeds depot\n• Packing by pallet\n- Invoices to the head office"
LINES = "Order number SO7002\nOrder date 2024-07-30\nQuantity 12\nUnit price 38.49"


@pytest.mark.parametrize("text, lead", [(BRACKETS, 1), (ZH_DOTS, 0), (BULLETS, 0)])
def test_p1_7_every_list_item_is_its_own_unit_and_passage(fixes, text, lead):
    lines = text.split("\n")
    assert [t for _, t in cut(text)] == lines
    got = [p["text"] for p in passages(text + "\n\n| A | B |\n|---|---|\n| 1 | 2 |\n")][:-1]   # a table follows the list
    assert got[lead:] == lines[1 + lead:] if lead else got == lines
    if lead:                                                # the lead-in shares the passage of the first item
        assert got[0] == f"{lines[0]}\n\n{lines[1]}" and len(got) == 3


def test_p1_7_one_marked_line_and_a_decimal_number_at_a_line_start_are_no_list(fixes, monkeypatch):
    texts = ["The price is\n1) fixed for the year.", "The parts weigh\n1.5 kg and\n2.5 kg in turn."]
    got = [cut(t) for t in texts]
    monkeypatch.delenv("V2_LINK_FIXES")
    assert got == [cut(t) for t in texts]


def test_p1_8_four_label_and_value_lines_without_colons_are_fields_and_two_are_not(fixes, monkeypatch):
    assert cut(LINES) == [("field", "Order number: SO7002"), ("field", "Order date: 2024-07-30"),
                          ("field", "Quantity: 12"), ("field", "Unit price: 38.49")]
    assert fields("订单编号 SO7002\n订单日期 2024年7月30日\n数量 12") == ["订单编号: SO7002", "订单日期: 2024年7月30日", "数量: 12"]
    two = "Quantity 12\nUnit price 38.49"
    same = "Chapter 1 Scope\nChapter 2 Price\nChapter 3 Delivery"   # one label three times: a list of headings
    got = [cut(two), cut(same)]
    monkeypatch.delenv("V2_LINK_FIXES")
    assert got == [cut(two), cut(same)] and not fields(two)


# ---------------------------------------------------------------- 2f: a change table by shape

CHANGES = """| Item | Agreed | Now |
|---|---|---|
| Order quantity | 6 | 8 |
| Delivery date | 2024-12-11 | 2024-12-18 |
"""
ROW = "Order quantity | Agreed: 6 | Now: 8"       # the row 6a reads
SHAPE = "Order quantity | Agreed: 6 ; Now: 8"       # by shape, no header word names the old column


def test_p1_9_a_table_of_a_label_and_two_like_values_under_change_wording_is_a_change_table(fixes):
    marked = cut("## Amendment of the order\n\n" + CHANGES)
    assert marked[1:] == [("field", SHAPE), ("field", "Delivery date | Agreed: 2024-12-11 ; Now: 2024-12-18")]
    titled = cut("# Change notice 7\n\nThe parties agree as follows.\n\n## Lines\n\n" + CHANGES)
    assert ("field", SHAPE) in titled                           # the title of the document marks the change
    plain = cut("## Order summary\n\n" + CHANGES)
    assert ("field", SHAPE) not in plain                        # no change wording: cut cell by cell, as today
    assert ("field", "Agreed: 6") in plain and ("text", "## Order summary · Row 1: Order quantity | 6") in plain
    mixed = cut("## Amendment of the order\n\n" + CHANGES.replace("| 6 | 8 |", "| 6 | see note |"))
    assert not [t for kind, t in mixed if " | Agreed: " in t and kind == "field"]   # a number and a text: no change


# ---------------------------------------------------------------- 6a: a change row whose link has no value

def dated(links, ident):
    return {(k["stated_value"], k.get("record_role")) for k in links if k["definition_id"] == ident}


def test_p1_10_a_change_row_link_without_a_value_gets_the_new_value_and_the_old_one_as_earlier(
        hosts, mfg, tmp_path, monkeypatch):
    about = lambda d: reply(lk(QTY, None, relation="is_about"))   # noqa: E731
    plain, before = run(mfg, tables(tmp_path, DATA), [ROW], [QTY], about, kind="field")
    assert dated(plain, QTY) == {(None, None)}                                 # off: as today
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    got, after = run(mfg, tables(tmp_path, DATA), [ROW], [QTY], about, kind="field")
    assert dated(got, QTY) == {("8", None), ("6", "earlier")}
    assert len(got) == len(plain) + 1 and len(after.calls) == len(before.calls)   # one more link, no model call more
    prose = "The order quantity changes from 6 to 8."                          # no change row: the link stays as it is
    kept, _ = run(mfg, tables(tmp_path, DATA), [prose], [QTY], about)
    assert dated(kept, QTY) == {(None, None)}


# ---------------------------------------------------------------- K2: the header-key step repeats no key

VENDOR_KEY = "Purchasing_Vendor.BusinessEntityID=1498"
KEYED = [FORM[0], "Reference: 418 for vendor account TRIKES0001", *FORM[2:]]


def test_p1_11_a_key_the_link_already_carries_appears_once(fixes, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    decide = one_each([(P + "UnitPrice", "38.49")])
    got, _ = run(mfg, tables(tmp_path, ROWS), KEYED, [P + "UnitPrice"], decide, foundation=write_foundation(tmp_path / "f"))
    ref = next(k for k in got if k["span"]["text"] == KEYED[1])
    assert keys(ref).count(VENDOR_KEY) == 1
    assert "Purchasing_PurchaseOrderHeader.PurchaseOrderID=418" in keys(ref) and len(set(keys(ref))) == len(keys(ref))


# ---------------------------------------------------------------- K1: the composite key of an association table

PV = "Purchasing_ProductVendor"
PRICE = M + PV + "/StandardPrice"
PAIRS = {"Production_Product": {"ProductID": ["707", "708"]}, "Purchasing_Vendor": {"BusinessEntityID": ["1498", "1500"]},
         PV: {"ProductID": ["707"], "BusinessEntityID": ["1498"], "StandardPrice": ["12.5000"]}}


def test_p1_12_an_association_row_that_exists_gets_its_composite_key_in_primary_key_order(hosts, mfg, tmp_path, monkeypatch):
    text = "Vendor 1498 supplies Product 707 at a standard price of 12.50."
    says = lambda d: reply(lk(PRICE, "12.50"))   # noqa: E731
    own = lambda links: [k for k in keys(only(links, PRICE)) if k.startswith(PV + ".")]   # noqa: E731
    folder = tables(tmp_path, PAIRS)
    assert own(build(mfg, folder, text, [PRICE], says)) == []                  # off: as today
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    link = only(build(mfg, folder, text, [PRICE], says), PRICE)
    assert own([link]) == [f"{PV}.ProductID=707", f"{PV}.BusinessEntityID=1498"]
    assert link["entity_key"] == "; ".join(keys(link))
    other = text.replace("1498", "1500")                                       # both parents exist, their row does not
    assert own(build(mfg, folder, other, [PRICE], says)) == []
    half = "Product 707 has a standard price of 12.50."                        # one parent key only
    assert own(build(mfg, folder, half, [PRICE], says)) == []


# ---------------------------------------------------------------- fix round 1 (review of 3 December 2026)

def off_same(monkeypatch, got, again):
    """`again` is run with V2_LINK_FIXES off and must give what `got` (run with it on) gave."""
    monkeypatch.delenv("V2_LINK_FIXES")
    assert got == again()


@pytest.mark.parametrize("row, labels", [
    ("| Nuts | pending | Blue |", ["Nuts", "pending", "Blue"]),
    ("| Nuts | TBD | TBD |", ["Nuts", "TBD", "TBD"]),
    ("| Nuts | n/a | Blue |", ["Nuts", "n/a", "Blue"])])
def test_i2_a_data_row_of_words_in_a_number_column_is_no_header_row(fixes, row, labels):
    table = f"| Product | Qty | Colour |\n|---|---|---|\n| Bolt | 4 | Red |\n{row}\n| Screws | 7 | Black |\n"
    assert fields(table) == ["Product: Bolt", "Qty: 4", "Colour: Red", f"Product: {labels[0]}", f"Qty: {labels[1]}",
                             f"Colour: {labels[2]}", "Product: Screws", "Qty: 7", "Colour: Black"]


WRAPPED = "The meeting was held on 5 March\nthe invoice was sent on 7 March\nand paid on 9 April"
ADDRESS = "Unit 5 Park Road\nBlock 3 Tower A\nLevel 2 Wing B"


@pytest.mark.parametrize("text", [WRAPPED, ADDRESS])
def test_i3_wrapped_prose_and_address_lines_are_no_fields(fixes, monkeypatch, text):
    got = cut(text)
    assert not [t for kind, t in got if kind == "field"]
    off_same(monkeypatch, got, lambda: cut(text))


def test_i3_a_label_line_with_a_number_date_amount_or_code_value_is_a_field(fixes):
    assert fields("Order number SO7002\nOrder date 2024-07-30\nTotal USD 1,200.50\nQuantity 12 pcs") == [
        "Order number: SO7002", "Order date: 2024-07-30", "Total USD: 1,200.50", "Quantity: 12 pcs"]


def test_i4_a_bold_word_in_a_note_is_no_label(fixes, monkeypatch):
    text = "Purchase order no.: PO7001\nOrder date: 2024-11-02\n**Note:** see **clause 4** for details\nSubtotal: 17.00 USD\n"
    got = fields(text)
    assert len(got) == 4 and got[2].startswith("Note:") and "clause 4" in got[2]
    off_same(monkeypatch, got, lambda: fields(text))


def test_i5_a_change_table_names_the_old_column_by_a_header_word_or_it_sets_no_earlier(fixes):
    from semantic_pipeline_v2.evidence_links import _change_row
    unnamed = cut("## Amendment of the order\n\n" + CHANGES.replace("Agreed | Now", "Proposal | Agreed"))
    assert [t for k, t in unnamed if k == "field"][0] == "Order quantity | Proposal: 6 ; Agreed: 8"
    assert _change_row("Order quantity | Proposal: 6 ; Agreed: 8") is None            # no old and new value: no `earlier`
    named = cut("## Amendment of the order\n\n" + CHANGES.replace("Agreed | Now", "Previous | Agreed"))
    assert named[1] == ("field", "Order quantity | Previous: 6 | Agreed: 8") and _change_row(named[1][1]) == ("6", "8")
    other = cut("## Amendment of the order\n\n" + CHANGES.replace("Agreed | Now", "Agreed | Original"))   # the old one is second
    assert other[1] == ("field", "Order quantity | Original: 8 | Agreed: 6") and _change_row(other[1][1]) == ("8", "6")


def test_i5_a_revised_stock_list_of_two_places_is_no_change_table(fixes):
    stock = "## Revised stock list\n\n| Item | Warehouse A | Warehouse B |\n|---|---|---|\n| Bolt | 6 | 8 |\n| Nut | 5 | 9 |\n"
    got = cut(stock)
    assert not [t for k, t in got if " | Warehouse A:" in t]


def test_i6_a_one_row_table_whose_first_cell_is_1_keeps_the_cell(fixes):
    assert fields("| Qty | Price | Unit |\n|---|---|---|\n| 1 | 9.99 | pcs |\n") == ["Qty: 1", "Price: 9.99", "Unit: pcs"]


def test_i7_only_a_passage_the_list_cut_made_is_batched_and_never_one_with_change_wording(hosts, monkeypatch):
    from semantic_pipeline_v2.evidence_links import _batchable

    def item(text, **extra):
        return {"offer": ["d"], "label_match": None, "element_kind": "text", "text": text, **extra}
    one, change = item("2) Packing is by pallet"), item("2) The quantity changes from 6 to 8")
    prose = item("Notes follow.\n- Packing by pallet\n- Delivery to Leeds")        # two marked lines: not one list item
    assert not _batchable(one)                                                         # switch off
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    assert _batchable(one) and not _batchable(change) and not _batchable(prose)
    assert _batchable(item("Notes follow.\n\n1) Packing is by pallet"))                # lead-in shares the first item
    monkeypatch.delenv("V2_AMENDMENTS")
    assert not _batchable(one)                                                         # the list cut is off


def test_i1_with_no_known_entity_the_items_of_a_list_share_one_shortlist_call(hosts, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_PROSE_PASS", "1")
    monkeypatch.setenv("V2_INTERPRET_WORKERS", "1")
    folder = tables(tmp_path, ROWS)
    off = requests(mfg, folder, PLAIN_LIST, known=False)
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    on = requests(mfg, folder, PLAIN_LIST, known=False)
    assert on[1] > off[1] and on[0] == off[0]               # four items, no request more than for the one passage of today


def test_m6_the_document_line_stays_in_the_context_of_every_list_item_and_label_line(fixes, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_INTERPRET_WORKERS", "1")
    text = "# Purchase order 418\n\nNotes\n- Delivery to the Leeds depot\n- Packing by pallet\n- Invoices to the head office\n\n" + LINES
    rows, chat = passages(text), Recorder(one_each([(P + "UnitPrice", "38.49")]))
    build_links(mfg, rows, FakeMapper(mfg, [P + "UnitPrice"]), Interpreter(chat), EntityKeys(mfg, tables(tmp_path, ROWS)),
                title="Purchase order 418", source_kind="document")
    seen = [c for _, user in chat.calls for c in ([p["context"] for p in json.loads(user).get("passages", [])]
                                                  or [json.loads(user).get("context", "")])]
    assert seen and all("Document: Purchase order 418" in c for c in seen)
    assert len(rows) > 3


def test_k6a_every_link_a_change_row_makes_or_completes_carries_the_change_row_flag(hosts, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    about = lambda d: reply(lk(QTY, None, relation="is_about"))   # noqa: E731
    got, _ = run(mfg, tables(tmp_path, DATA), [ROW], [QTY], about, kind="field")
    mine = [k for k in got if k["definition_id"] == QTY]
    assert len(mine) == 2
    assert all(any(f["rule"] == "change_row_value" for f in k["notes"].get("flag", [])) for k in mine)


def test_i8_a_composite_key_is_read_with_every_own_table_key_of_the_row(hosts, monkeypatch):
    from semantic_pipeline_v2 import entity_report as er
    seen = []

    class Model:
        columns = {PV: {"ProductID", "BusinessEntityID", "StandardPrice"}}
        ws = {}
        latest = staticmethod(lambda pg, table: None)

    monkeypatch.setattr(er, "query_field", lambda ws, ident, filters, pg, dates=(): seen.append([(f.field, f.value) for f in filters]))
    link = {"definition_id": PRICE, "entity_keys": [{"key": f"{PV}.ProductID=707"}, {"key": f"{PV}.BusinessEntityID=1498"}]}
    er._recorded(Model, None, {"value": "x"}, link)
    assert seen[-1] == [("ProductID", "707")]                                           # off: the first key, as today
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    er._recorded(Model, None, {"value": "x"}, link)
    assert seen[-1] == [("ProductID", "707"), ("BusinessEntityID", "1498")]
    half = {**link, "entity_keys": link["entity_keys"][:1]}
    er._recorded(Model, None, {"value": "x"}, half)
    assert seen[-1] == [("ProductID", "707")]                                           # one key of a table: as before


# ---------------------------------------------------------------- fix round 2

class Shortlister(Recorder):
    """A scripted chat: the shortlist of a text with several passages (the shared one of a list) is `shared`."""
    def complete(self, system, user):
        data = json.loads(user)
        if "definitions" in data:
            self.calls.append((system, user))
            ids = [d["id"] for d in data["definitions"]][:3]
            return json.dumps({"ids": self.shared if "\n\n" in data["passage"] else list(dict.fromkeys(ids))})
        return super().complete(system, user)


@pytest.mark.parametrize("shared", [[], "some"])
def test_r2_1_an_empty_shared_shortlist_sends_the_items_one_by_one_in_two_step(hosts, mfg, tmp_path, monkeypatch, shared):
    monkeypatch.setenv("V2_CANDIDATE_VARIANT", "two_step")
    monkeypatch.setenv("V2_INTERPRET_WORKERS", "1")
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    rows = passages(PLAIN_LIST)
    assert len(rows) == 4
    chat = Shortlister(one_each([(P + "UnitPrice", "10.00")]))
    mapper = FakeMapper(mfg, [P + "UnitPrice"])
    chat.shared = [] if shared == [] else [P + "UnitPrice"]
    links = build_links(mfg, rows, mapper, Interpreter(chat), EntityKeys(mfg, tables(tmp_path, ROWS)),
                        title="Purchase order", source_kind="document")
    lists = [json.loads(u) for _, u in chat.calls if "definitions" in json.loads(u)]
    if shared == []:
        assert len(lists) == 1 + 4                              # the shared call, then one shortlist per item
        assert any(k["definition_id"] == P + "UnitPrice" and k["stated_value"] == "10.00" for k in links)   # an item still links
    else:
        assert len(lists) == 1                                  # one shared call for the whole list


CHANGE_3 = ("# Amendment 2\n\nThe parties agree:\n1) The unit price changes from 9.00 to 10.00\n"
            "2) The quantity changes from 6 to 8\n3) The delivery date moves from 2024-12-11 to 2024-12-18\n")


def test_r2_2_a_list_of_up_to_three_change_items_stays_one_passage_and_four_or_more_are_cut(fixes):
    assert len(passages(CHANGE_3)) == len(passages(CHANGE_3.replace("1) ", "- ").replace("2) ", "- ").replace("3) ", "- ")))
    assert len(passages(CHANGE_3)) == 1
    four = CHANGE_3 + "4) The packing changes from 4 to 6 per pallet\n"
    assert len(passages(four)) == 4
    mixed = CHANGE_3.replace("3) The delivery date moves from 2024-12-11 to 2024-12-18", "3) Packing is by pallet")
    assert len(passages(mixed)) == 3                            # not every item has change wording: cut as before


# ---------------------------------------------------------------- P1-13: the switch off changes nothing

ZH_FORM = "采购订单号：PO418\n供应商编号：TRIKES0001\n订单日期：2024年8月3日\n\n| 序号 | 产品 | 数量 |\n|---|---|---|\n| 1 | 轮胎 | 550 |"
BEFORE_AFTER = "## Amendment\n\n| Item | Previous | Revised |\n|---|---|---|\n| Order quantity | 6 | 8 |\n"
PAGES = (COLON, GAP, KV, ZH_FORM, BEFORE_AFTER, QTY_TABLE, COUNTED, STACKED, TOTALS, CELLS, TWO_BOLD, BRACKETS, ZH_DOTS,
         BULLETS, LINES, "## Amendment of the order\n\n" + CHANGES)
OFF_DIGEST = "184a097231077b3d6d1c9e0ce08238c545fc3b7df136e586f1dd17086314b79f"   # at HEAD ffe0b1e, before the change


def off_scenarios(mfg, folder):
    """Passages and chunk ids of existing and new fixture pages; links and keys of four scripted documents."""
    out = [json.dumps(passages(page), ensure_ascii=False, sort_keys=True) for page in PAGES]
    decide = one_each([(P + "UnitPrice", "38.49")])
    for n, texts in enumerate((FORM, KEYED)):                  # round 3d's form, with and without a repeated key
        (folder / f"t{n}").mkdir()
        links, _ = run(mfg, tables(folder / f"t{n}", ROWS), texts, [P + "UnitPrice"], decide,
                       foundation=write_foundation(folder / f"f{n}"))
        out.append(to_jsonl(links))
    (folder / "pv").mkdir()
    out.append(to_jsonl(build(mfg, tables(folder / "pv", PAIRS), "Vendor 1498 supplies Product 707 at a standard price of 12.50.",
                              [PRICE], lambda d: reply(lk(PRICE, "12.50")))))
    for kind, says in (("field", lk(QTY, None, relation="is_about")), ("field", lk(QTY, "8"))):
        links, _ = run(mfg, tables(folder / "pv", DATA), [ROW, "Order quantity | Previous: 6 | Revised: 8"], [QTY],
                       lambda d: reply(says), kind=kind)
        out.append(to_jsonl(links))
    return sha256("\n".join(out).encode()).hexdigest()


def test_p1_13_with_the_switch_off_passages_ids_links_and_keys_are_those_of_before(hosts, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    assert off_scenarios(mfg, tmp_path) == OFF_DIGEST
    for name in HOSTS:                                         # the fixes alone, without their host mechanisms, cut nothing
        monkeypatch.delenv(name)
    plain = [passages(page) for page in PAGES]
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    assert [passages(page) for page in PAGES] == plain


# ---------------------------------------------------------------- P1-14: no model request more

ORDER = """# Purchase order

Purchase order: 418
Order date: 2024-11-02
**Vendor:** Northwind Cycles **Ship method:** OVERSEAS - DELUXE

Terms 30 days net
Incoterms FOB 2020
Currency USD 1

- Delivery to the Leeds depot in week 48
- Packing by pallet, 4 per pallet

""" + TOTALS + "\n## Amendment of the order\n\n" + CHANGES


CHANGE_LIST = ("# Amendment 2 to purchase order 418\n\nThe parties agree:\n1) The unit price changes from 9.00 to 10.00\n"
               "2) The quantity changes from 6 to 8\n3) The delivery date moves from 2024-12-11 to 2024-12-18\n4) Packing is by pallet\n")
PLAIN_LIST = ("# Purchase order 418\n\nNotes\n- Delivery to the Leeds depot\n- Packing by pallet\n- Invoices to the head office\n"
              "- Unit price 10.00 holds for the year\n")


def requests(mfg, folder, pages, known=True):
    rows = passages(pages)
    chat = Recorder(one_each([(P + "UnitPrice", "10.00")]))
    links = build_links(mfg, rows, FakeMapper(mfg, [P + "UnitPrice"]), Interpreter(chat), EntityKeys(mfg, folder),
                        title="Purchase order", source_kind="document",
                        foundation=write_foundation(folder / "f") if known else None)
    assert any("foundation" in k["notes"] for k in links) == known   # known: the product path; else a shortlist call each
    return len(chat.calls), len(rows)


@pytest.mark.parametrize("verify", ["", "flag"])
def test_p1_14_a_scripted_run_of_one_document_sends_no_request_more(hosts, mfg, tmp_path, monkeypatch, verify):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    monkeypatch.setenv("V2_PROSE_PASS", "1")
    monkeypatch.setenv("V2_LINK_VERIFY", verify)
    monkeypatch.setenv("V2_INTERPRET_WORKERS", "1")
    folder = tables(tmp_path, ROWS)
    one = "Purchase order: 418\n\n" + BEFORE_AFTER             # a change table of today: the same passages either way
    docs = (one, ORDER, PLAIN_LIST, CHANGE_LIST, CHANGE_3)   # CHANGE_LIST: three change items and a fourth that is not one
    off = [requests(mfg, folder, d) for d in docs]
    off_unknown = [requests(mfg, folder, d, known=False) for d in docs]
    monkeypatch.setenv("V2_LINK_FIXES", "1")
    on = [requests(mfg, folder, d) for d in docs]
    on_unknown = [requests(mfg, folder, d, known=False) for d in docs]
    print("P1-14 (requests, passages) known off", off, "on", on, "unknown off", off_unknown, "on", on_unknown)
    assert on[0] == off[0]                                     # the same passages: the same number of requests
    assert on[1][1] != off[1][1] and on[1][0] <= off[1][0]     # a form cut in other passages: no request more
    assert on[2][1] > off[2][1] and on[2][0] == off[2][0]      # a list cut into its items: the same number of requests
    assert on_unknown[2][1] > off_unknown[2][1] and on_unknown[2][0] == off_unknown[2][0]   # I-1: no entity, one shortlist call
    assert on_unknown[1][0] <= off_unknown[1][0]
    # I-7: a list item with change wording is asked alone (as a change row of a table is); that costs one request each
    assert on[3][1] == 4 and on[3][0] == off[3][0] + 3 and on_unknown[3][0] == off_unknown[3][0] + 3
    assert on[4] == off[4] and on_unknown[4] == off_unknown[4]   # three change items and no other: one passage, as today


# ---------------------------------------------------------------- fix round 3: the counter that skips, the pair line

ROUTING = """| Step | Work centre | Start date | Hours |
|---|---|---|---|
| 1 | Frame Forming | 2025-03-03 | 2.5 |
| 2 | Subassembly | 2025-03-04 | 1.0 |
| 6 | Frame Welding | 2025-03-05 | 3.0 |
"""
SHIP_LINES = """Order date 2024-07-30
Ship method  CARGO TRANSPORT 5
Subtotal 17321.50
"""


def test_p1_fix3_a_first_column_that_starts_at_1_and_increases_is_a_counter(fixes):
    got = fields(ROUTING)
    assert not [f for f in got if f.startswith("Step")]
    assert "Work centre: Frame Welding" in got
    descending = ROUTING.replace("| 2 |", "| 7 |")           # 1, 7, 6 does not increase: no counter
    assert "Step: 7" in fields(descending)


def test_p1_fix3_a_label_line_that_already_reads_as_a_pair_is_not_rewritten(fixes):
    got = fields(SHIP_LINES)
    assert "Ship method: CARGO TRANSPORT: 5" not in got
    assert "Ship method: CARGO TRANSPORT 5" in got          # the gap line stays one pair, value "CARGO TRANSPORT 5"


def test_p1_fix3_known_limit_rising_quantities_from_1_read_as_a_counter():
    """Pins the known limit of rule 2a (review of fix round 3): 1, 10, 50 counts as a counter."""
    from semantic_pipeline_v2.chunk_index import _counts
    assert _counts(["1", "10", "50"])
    assert not _counts(["2", "10", "50"]) and not _counts(["1", "1", "2"]) and not _counts(["1", "x"])
