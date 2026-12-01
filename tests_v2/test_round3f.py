"""Round 3f (27 November 2026): two defects of Pipeline A on forms cut per field. OF-42: a report form that names the
customer it reports was taken to be about that customer, so its own fields were not offered, and the F2 business-side
check withdrew them (the model has no column that joins a reported entity to a customer; the given foundation does).
OF-43: a form with more field passages than the chunk limit left the rest not processed although its fields are batched.

The finance tests read the pack's given finance foundation (read-only) over made-up rows; the manufacturing tests use
the synthetic foundation of test_ontology_foundation. Model replies are scripted test doubles.
"""
import json

import pytest

from test_key_match import FIN_TABLES, tables
from test_ontology_foundation import DATA, H, ROUND2, SUB, SALES_PRICE, write_foundation
from test_round3b_forms import CUSTOMER, HEADER, NAME, FakeMapper, Recorder, batches, one_each, run
from semantic_pipeline_v2 import foundation as fd, link_measures as lm
from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import load_workspace

F = "financial-services:definition:finance_workbook_demo/field/"
AMOUNT, NATIONALITY = F + "STR_Transaction/AmountOriginal", F + "STR_AccountEntity/Nationality"
SWITCHES = (*ROUND2, "V2_FORM_FIELDS", "V2_FORM_BATCH", "V2_ZH_LINKING", "V2_MAX_LINKED_CHUNKS")
# A report form read field by field, as the embedded form reader writes it; the reported entity's ID is a customer's.
REPORT = ['xfa: data/STR[1]/Header[1]/FormType[1] = "STR"',
          'xfa: data/STR[1]/EntityProfile[1]/Entity[1]/Identification[1]/IdNo[1] = "CUST00003"',
          'xfa: data/STR[1]/EntityProfile[1]/Entity[1]/Nationality[1] = "SG"',
          'xfa: data/STR[1]/SuspiciousTransaction[1]/Transaction[1]/AmountOriginal[1] = "500.00"']


@pytest.fixture(scope="module")
def fin():
    return load_workspace("financial-services")


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def off(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def given():
    return fd.load("financial-services", environ={"V2_FOUNDATION": "1"})


def entity_of(fin, folder, foundation, text, title=""):
    keys = EntityKeys(fin, folder)
    keys.foundation = foundation
    return fd.document_entity(foundation, keys.model, keys, text, title)


# ---------------------------------------------------------------- OF-42: the document's entity is the type it names

def test_of42_a_form_that_names_its_own_type_is_about_that_type_not_the_customer_it_reports(off, fin, tmp_path, given):
    entity, why = entity_of(fin, tables(tmp_path, FIN_TABLES), given, "\n".join(REPORT))
    assert entity == "SuspiciousTransactionReport", why
    assert {"STR_Transaction.AmountOriginal", "STR_AccountEntity.Nationality", "Customers.CustomerID"} <= set(
        given.offered_fields(entity))                     # its own fields, and the customer it mentions


def test_of42_a_form_that_names_the_type_of_the_record_it_states_keeps_that_entity(off, fin, tmp_path, given):
    text = "Customer profile\nCustomer ID: CUST00003\nRelationship manager: RM One\nSegment: SME"
    assert entity_of(fin, tables(tmp_path, FIN_TABLES), given, text)[0] == "Customer"


def test_of42_a_form_with_no_stated_record_is_unchanged(off, fin, tmp_path, given):
    text = "\n".join(r for r in REPORT if "CUST" not in r)
    assert entity_of(fin, tables(tmp_path, FIN_TABLES), given, text)[0] is None


def test_of42_a_relationship_of_the_foundation_joins_two_tables_the_model_does_not_join(off, fin, tmp_path, given):
    keys = EntityKeys(fin, tables(tmp_path, FIN_TABLES))
    assert not lm.fits_document(keys, "STR_AccountEntity", {"Customers"})   # without the foundation: as before
    keys.foundation = given                                                 # a reported entity is a customer
    assert lm.fits_document(keys, "STR_AccountEntity", {"Customers"}) and lm.fits_document(keys, "STR_Transaction", {"Customers"})
    assert not lm.fits_document(keys, "RelationshipManagers", {"STR_Transaction"})
    keys.foundation = None
    assert not lm.fits_document(keys, "STR_AccountEntity", {"Customers"})   # the reach follows the foundation in use


def test_of42_the_manufacturing_foundation_adds_no_reach_to_its_model(off, mfg):
    keys = EntityKeys(mfg)
    plain = {t: set(r) for t, r in lm._reach(keys).items()}
    keys.foundation = fd.load("manufacturing", environ={"V2_FOUNDATION": "1"})
    assert {t: set(r) for t, r in lm._reach(keys).items()} == plain


def test_of42_the_report_forms_own_fields_are_offered_and_linked(off, fin, tmp_path, given, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    monkeypatch.setenv("V2_FORM_BATCH", "8")
    rows = [{"chunk_id": f"c{n}", "source_id": "src:str", "source_revision": "a" * 64, "start_offset": n * 100,
             "end_offset": n * 100 + len(t), "page": 0, "text": t, "speaker": None, "element_kind": "field"}
            for n, t in enumerate(REPORT)]
    chat = Recorder(one_each([(NATIONALITY, "SG"), (AMOUNT, "500.00")]))
    links = build_links(fin, rows, FakeMapper(fin, [NATIONALITY, AMOUNT]), Interpreter(chat),
                        EntityKeys(fin, tables(tmp_path, FIN_TABLES)), title="customer-form2.pdf",
                        source_kind="document", foundation=given)
    assert sorted((k["definition_id"], k["stated_value"]) for k in links if k["definition_id"]) == sorted(
        [(NATIONALITY, "SG"), (AMOUNT, "500.00")])
    assert {k["notes"]["foundation"]["entity"] for k in links} == {"SuspiciousTransactionReport"}
    assert {AMOUNT, NATIONALITY} <= {c["id"] for c in batches(chat)[0]["candidates"]}


# ---------------------------------------------------------------- OF-43: batched field passages past the chunk limit

FIELDS = [HEADER, "Customer account: AW00029847", "Subtotal: 713.796", "Unit price: 356.898", "Product: Road Frame",
          "Due date: 2024-06-10", "Tax: 57.10", "Freight: 17.84"]
PAIRS = [(CUSTOMER, "AW00029847"), (SUB, "713.796"), (SALES_PRICE, "356.898"), (NAME, "Road Frame"),
         (H + "DueDate", "2024-06-10"), (H + "TaxAmt", "57.10"), (H + "Freight", "17.84")]


def test_of43_the_field_passages_past_the_limit_of_a_batched_form_are_linked_with_no_more_deciding_calls(
        off, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "2")
    monkeypatch.setenv("V2_MAX_LINKED_CHUNKS", "4")
    got, chat = run(mfg, tables(tmp_path, DATA), FIELDS, [i for i, _ in PAIRS], one_each(PAIRS), foundation=f, kind="field")
    assert not [k for k in got if k["status"] == "not_processed"]
    assert sorted((k["definition_id"], k["stated_value"]) for k in got if k["definition_id"]) == sorted(PAIRS)
    assert [len(b["passages"]) for b in batches(chat)] == [4, 4]            # the two calls of four passages at the limit


def test_of43_a_batch_grows_at_most_to_twice_its_size_and_the_rest_stays_not_processed(off, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "2")
    monkeypatch.setenv("V2_MAX_LINKED_CHUNKS", "2")
    got, chat = run(mfg, tables(tmp_path, DATA), FIELDS, [i for i, _ in PAIRS], one_each(PAIRS), foundation=f, kind="field")
    assert [len(b["passages"]) for b in batches(chat)] == [4]
    assert [k["chunk_id"] for k in got if k["status"] == "not_processed"] == ["c4", "c5", "c6", "c7"]


def test_of43_without_a_known_entity_or_without_batches_the_limit_is_as_before(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_MAX_LINKED_CHUNKS", "4")
    monkeypatch.setenv("V2_FORM_BATCH", "2")
    plain, _ = run(mfg, tables(tmp_path, DATA), FIELDS, [i for i, _ in PAIRS], one_each(PAIRS), kind="field")
    assert [k["chunk_id"] for k in plain if k["status"] == "not_processed"] == ["c4", "c5", "c6", "c7"]
    monkeypatch.setenv("V2_FORM_BATCH", "1")
    single, _ = run(mfg, tables(tmp_path, DATA), FIELDS, [i for i, _ in PAIRS], one_each(PAIRS),
                    foundation=write_foundation(tmp_path / "f"), kind="field")
    assert [k["chunk_id"] for k in single if k["status"] == "not_processed"] == ["c4", "c5", "c6", "c7"]


# ---------------------------------------------------------------- OF-50: a document's own number is no record key

@pytest.mark.parametrize("ref", ["PO-418", "REQ-418", "PUR-418", "ORD-418", "P-418", "No-418", "418"])
def test_of50_fix1_any_label_before_the_number_still_names_the_row_that_agrees_by_its_own_values(off, mfg, tmp_path, ref):
    from test_round3d import ROWS, header
    assert header(mfg, tmp_path, ROWS, f"Ref. {ref}\nPlaced with Northwind Cycles\nDate placed 2024/11/02") == [
        ("Purchasing_PurchaseOrderHeader", "PurchaseOrderID", "418")]       # a date of its own and its vendor: as round 3d


def test_of50_fix1_a_row_that_agrees_only_through_one_shared_parent_row_names_nothing(off, mfg, tmp_path):
    from test_round3d import ROWS, header
    # The vendor's name and account number agree; nothing of the order's own row does: the vendor is shared by orders.
    assert header(mfg, tmp_path, ROWS, "Ref. 418\nPlaced with Northwind Cycles\nVendor account TRIKES0001") == []


@pytest.mark.parametrize("own", ["MFG-110", "MFG 110", "MFG#110", "MFG/110"])
def test_of50_the_dispatch_notice_of_one_sales_order_is_about_that_order(off, mfg, monkeypatch, own):
    from pathlib import Path
    from semantic_pipeline_v2.chunk_index import units_from_pages
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    md = (Path(__file__).resolve().parents[1] / "demo_data/manufacturing/documents/pack2/markdown/MFG-110.md").read_text()
    md = md.replace("Document ID: MFG-110", f"Document ID: {own}")
    text = "\n".join(u["text"][:2000] for u in units_from_pages([{"index": 0, "markdown": md}]))
    f, keys = fd.load("manufacturing", environ={"V2_FOUNDATION": "1"}), EntityKeys(mfg)
    keys.foundation = f
    found = fd.header_keys(f, keys.model, keys, text)
    assert "Purchasing_PurchaseOrderHeader" not in {t for t, _, _, _ in found}
    assert fd.document_entity(f, keys.model, keys, text, "MFG-110", header=found)[0] == "SalesOrder"


# ---------------------------------------------------------------- fix report 1 (task review 1)

@pytest.mark.parametrize("title, text", [
    ("Branch visit note", "Branch visit note\nParty CUST00004 met us."),
    ("", "# Account review\nParty CUST00004 holds a current account."),
    ("", "# RM call note\nParty CUST00004 called.")])
def test_i1_an_opening_that_names_a_type_with_records_of_its_own_keeps_the_stated_record(off, fin, tmp_path, given, title, text):
    # A branch, an account or a relationship manager can be a stated record; a word for it names no other document type.
    # The synthetic finance workbook of the pack holds their rows (no report rows), as in the live demo.
    assert entity_of(fin, None, given, text, title)[0] == "Customer"


def form_run(mfg, tmp_path, monkeypatch, **env):
    for k, v in {"V2_FORM_BATCH": "2", "V2_MAX_LINKED_CHUNKS": "4", **env}.items():
        monkeypatch.setenv(k, v)
    return run(mfg, tables(tmp_path, DATA), FIELDS, [i for i, _ in PAIRS], one_each(PAIRS),
               foundation=write_foundation(tmp_path / "f"), kind="field")


@pytest.mark.parametrize("env", [{"V2_AGREE_K": "3"}, {"V2_LINK_GROUPS": "1"}, {"V2_CANDIDATE_VARIANT": "expanded"}])
def test_i2_past_limit_fields_are_added_only_when_they_would_be_batched(off, mfg, tmp_path, monkeypatch, env):
    plain = Recorder.complete
    monkeypatch.setattr(Recorder, "complete", lambda self, system, user, sample=0: plain(self, system, user))   # votes
    got, _ = form_run(mfg, tmp_path, monkeypatch, **env)
    assert [k["chunk_id"] for k in got if k["status"] == "not_processed"] == ["c4", "c5", "c6", "c7"]


def test_i2_a_past_limit_field_the_model_left_unlinked_is_not_asked_again_by_label(off, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    for k, v in {"V2_FORM_BATCH": "2", "V2_MAX_LINKED_CHUNKS": "4"}.items():
        monkeypatch.setenv(k, v)
    got, chat = run(mfg, tables(tmp_path, DATA), FIELDS, [i for i, _ in PAIRS], one_each(PAIRS[:-1]),   # freight unlinked
                    foundation=write_foundation(tmp_path / "f"), kind="field")
    alone = [json.loads(u).get("passage") for _, u in chat.calls if "passages" not in json.loads(u)]
    assert "Freight: 17.84" not in alone and next(k for k in got if k["chunk_id"] == "c7")["status"] != "not_processed"


def test_i3_a_past_limit_field_gets_the_document_line_and_records_like_any_other(off, mfg, tmp_path, monkeypatch):
    for k, v in {"V2_FORM_BATCH": "2", "V2_MAX_LINKED_CHUNKS": "4", "V2_DOC_CONTEXT": "check"}.items():
        monkeypatch.setenv(k, v)
    got, _ = run(mfg, tables(tmp_path, DATA), FIELDS[:7] + ["Customer ID: 29847"], [i for i, _ in PAIRS], one_each(PAIRS),
                 foundation=write_foundation(tmp_path / "f"), kind="field")
    first, last = (next(k for k in got if k["chunk_id"] == c) for c in ("c1", "c7"))
    assert last["status"] != "not_processed"
    assert "Records this document names" in last["notes"]["context"] and "29847" in first["notes"]["context"]


def test_i4_a_batch_of_sixteen_passages_keeps_each_passages_links_apart(off, mfg, tmp_path, monkeypatch):
    texts = [HEADER] + [f"Line {n} unit price: {100 + n}.25" for n in range(15)]
    pairs = [(SALES_PRICE, f"{100 + n}.25") for n in range(15)]
    monkeypatch.setenv("V2_FORM_BATCH", "16")
    got, chat = run(mfg, tables(tmp_path, DATA), texts, [SALES_PRICE], one_each(pairs), foundation=write_foundation(tmp_path / "f"),
                    kind="field")
    assert [len(b["passages"]) for b in batches(chat)] == [16]
    assert sorted((k["chunk_id"], k["stated_value"]) for k in got if k["definition_id"]) == [
        (f"c{n + 1}", f"{100 + n}.25") for n in sorted(range(15), key=lambda n: f"c{n + 1}")]


# ---------------------------------------------------------------- fix report 2 (task review 2)

def many_orders(n=100):
    """Round 3d's rows with n purchase orders: 418 is the only one of vendor 1498; every order ships by method 5."""
    from test_round3d import ROWS
    ids = ["418"] + [str(1000 + i) for i in range(n - 1)]
    po = {"PurchaseOrderID": ids, "VendorID": ["1498"] + [str(2000 + i % 50) for i in range(n - 1)],
          "ShipMethodID": ["5"] * n,
          "OrderDate": ["2024-11-02 00:00:00.000"] + [f"2023-{1 + i % 12:02d}-{1 + i % 28:02d} 00:00:00.000" for i in range(n - 1)],
          "SubTotal": ["6987.7500"] + [f"{100 + i}.0000" for i in range(n - 1)]}
    vendors = {"BusinessEntityID": ["1498"] + [str(2000 + i) for i in range(50)],
               "AccountNumber": ["TRIKES0001"] + [f"OTHER{i:04d}" for i in range(50)],
               "Name": ["Northwind Cycles"] + [f"Vendor Number {i}" for i in range(50)]}
    ship = {"ShipMethodID": ["5"], "Name": ["CARGO TRANSPORT 5"], "ShipBase": ["8.9900"], "ShipRate": ["1.4900"]}
    return {**ROWS, "Purchasing_PurchaseOrderHeader": po, "Purchasing_Vendor": vendors, "Purchasing_ShipMethod": ship}


@pytest.mark.parametrize("text", [
    "Supplier order 418\nPlaced with Northwind Cycles\nVendor account TRIKES0001",
    "来料验收记录\n对应采购单 418  供货单位 Northwind Cycles  供应商编码 TRIKES0001"])
def test_n3_a_row_that_agrees_through_a_vendor_few_orders_share_names_the_order(off, mfg, tmp_path, text):
    from test_round3d import header
    assert header(mfg, tmp_path, many_orders(), text) == [("Purchasing_PurchaseOrderHeader", "PurchaseOrderID", "418")]


def test_n3_on_round_3d_rows_a_vendor_every_order_shares_proves_nothing(off, mfg, tmp_path):
    from test_round3d import ROWS, header   # orders 418 and 419 both have vendor 1498: the vendor does not single out 418
    assert header(mfg, tmp_path, ROWS, "Supplier order 418\nPlaced with Northwind Cycles\nVendor account TRIKES0001") == []


def test_n1_a_row_that_agrees_only_through_a_lookup_row_most_orders_share_names_nothing(off, mfg, tmp_path):
    from test_round3d import header
    assert header(mfg, tmp_path, many_orders(), "Reference 1005\nShipped by CARGO TRANSPORT 5\nBase 8.99, rate 1.49") == []


def test_n1_a_dispatch_notice_whose_date_matches_the_purchase_order_its_number_names_stays_about_the_sales_order(off, mfg,
                                                                                                                monkeypatch):
    from pathlib import Path
    from semantic_pipeline_v2.chunk_index import units_from_pages
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    md = (Path(__file__).resolve().parents[1] / "demo_data/manufacturing/documents/pack2/markdown/MFG-110.md").read_text()
    md = md.replace("Date: 2024-09-05", "Date: 2023-03-17")          # purchase order 110's ship date
    text = "\n".join(u["text"][:2000] for u in units_from_pages([{"index": 0, "markdown": md}]))
    f, keys = fd.load("manufacturing", environ={"V2_FOUNDATION": "1"}), EntityKeys(mfg)
    keys.foundation = f
    found = fd.header_keys(f, keys.model, keys, text)
    assert "Purchasing_PurchaseOrderHeader" not in {t for t, _, _, _ in found}
    assert fd.document_entity(f, keys.model, keys, text, "MFG-110", header=found)[0] == "SalesOrder"


def test_n1_an_order_form_keeps_its_key_when_it_states_its_vendor_by_label(off, mfg, tmp_path):
    from test_round3d import header   # a purchase order holds its vendor: consistent with what the form labels
    assert header(mfg, tmp_path, many_orders(), "Ref. 418\nVendor ID: 1498\nDate placed 2024/11/02\nAmount 6,987.75") == [
        ("Purchasing_PurchaseOrderHeader", "PurchaseOrderID", "418")]


@pytest.mark.parametrize("missing", ["Accounts", "RelationshipManagers", "Branches"])
@pytest.mark.parametrize("title, text", [
    ("Branch visit note", "Branch visit note\nParty CUST00004 met us."),
    ("", "# Account review\nParty CUST00004 holds a current account."),
    ("", "# RM call note\nParty CUST00004 called.")])
def test_n2_whether_a_type_can_be_a_stated_record_comes_from_the_model_not_from_a_table_file(off, fin, tmp_path, given,
                                                                                            missing, title, text):
    import shutil
    from semantic_pipeline_v2.workspace import FINANCE_PROJECTIONS
    folder = tmp_path / "data"
    shutil.copytree(FINANCE_PROJECTIONS, folder)
    (folder / f"{missing}.csv").unlink(missing_ok=True)
    assert entity_of(fin, folder, given, text, title)[0] == "Customer"


# ---------------------------------------------------------------- fix report 3 (task review 3)

def pack_doc(name, mfg, extra="", replace=None, title=None):
    """A pack-2 document's text with `extra` lines after its entity scope, its header keys and its entity."""
    from pathlib import Path
    from semantic_pipeline_v2.chunk_index import units_from_pages
    md = (Path(__file__).resolve().parents[1] / f"demo_data/manufacturing/documents/pack2/markdown/{name}.md").read_text()
    for a, b in (replace or {}).items():
        md = md.replace(a, b)
    if extra:
        head, rest = md.split("Entity scope:", 1)
        line, tail = rest.split("\n", 1)
        md = f"{head}Entity scope:{line}\n{extra}\n{tail}"
    text = "\n".join(u["text"][:2000] for u in units_from_pages([{"index": 0, "markdown": md}]))
    f, keys = fd.load("manufacturing", environ={"V2_FOUNDATION": "1"}), EntityKeys(mfg)
    keys.foundation = f
    found = fd.header_keys(f, keys.model, keys, text)
    return {x[3].split("=", 1)[0].split(".", 1)[0] + "=" + x[2] for x in found}, \
        fd.document_entity(f, keys.model, keys, text, title or md.split("\n# ", 1)[1].split("\n", 1)[0], header=found)[0]


@pytest.mark.parametrize("extra", ["", "Customer ID: 29745", "Drop-ship for sales order SO55272", "Work order 62907"])
def test_b_a_purchase_order_that_cites_another_record_keeps_its_key_and_stays_the_entity(off, mfg, monkeypatch, extra):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    keys, entity = pack_doc("MFG-103", mfg, extra)
    assert "PurchaseOrder=325" in keys
    # Not PurchaseOrder for the three citing lines: their labelled customer, sales order or work order with the labelled
    # product leave Product as the one type that holds every labelled record, with or without the key (as before 3f).
    assert entity == ("PurchaseOrder" if not extra else "Product")


@pytest.mark.parametrize("replace", [{}, {"Date: 2024-09-05": "Date: 2023-03-17"},
                                     *({"Document ID: MFG-110": f"Document ID: {own}"} for own in ("MFG 110", "MFG#110", "MFG/110"))])
def test_b_the_dispatch_notice_shows_no_purchase_order_key_and_stays_about_its_sales_order(off, mfg, monkeypatch, replace):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    keys, entity = pack_doc("MFG-110", mfg, replace=replace)
    assert not any(k.startswith("PurchaseOrder=") for k in keys) and entity == "SalesOrder"


# ---- finding G (review 4): one cited record must not become a rival that takes the order's own key --------------------

SHEET = "Supplier order sheet\nRef 325\nDate placed 2024-04-24\nSubtotal 1497.51\nSupplier Australia Bike Retailer\n"


def sheet(mfg, extra=""):
    f, keys = fd.load("manufacturing", environ={"V2_FOUNDATION": "1"}), EntityKeys(mfg)
    keys.foundation = f
    text = SHEET + extra
    found = fd.header_keys(f, keys.model, keys, text)
    entity, _ = fd.document_entity(f, keys.model, keys, text, "", header=found)
    return [f"{f.entity_of_table(t, keys.model)}={v}" for t, _, v, _ in found], entity


@pytest.mark.parametrize("extra", ["", "Customer ID: 29745\n", "Drop-ship for sales order SO55272\n", "Work order 62907\n"])
def test_g_an_order_sheet_that_cites_one_record_keeps_its_key_and_is_not_about_the_cited_record(off, mfg, monkeypatch, extra):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    keys, entity = sheet(mfg, extra)
    assert "PurchaseOrder=325" in keys
    assert entity == ("PurchaseOrder" if not extra else None)   # two types that fit: unsure, as before round 3f
