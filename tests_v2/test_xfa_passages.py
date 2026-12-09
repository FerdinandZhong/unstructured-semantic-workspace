"""Task A2 of docs/plans/2026-12-09-v2-doc-db-summaries.md: `V2_XFA_PASSAGES`, readable passages for an XFA form
(FA-1 to FA-6, FA-10) and the form-to-table reader fix. Made-up forms; no network, no model call."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from semantic_pipeline_v2 import chunk_index, xfa
from semantic_pipeline_v2.chunk_index import units_from_pages
from semantic_pipeline_v2.physical_mapping import labelled_fields
from semantic_pipeline_v2.semantic_retrieval import label_query

SWITCH = "V2_XFA_PASSAGES"
NARRATIVE = "Subject " + "was seen placing large chips at the baccarat table and leaving. " * 6


def casino_lines():
    f = [("Header[1]/FormType[1]", "STR"), ("Header[1]/FormVersion[1]", "3.2"),
         ("ReportingInstitution[1]/InstitutionType[1]", "CASO"),
         ("ReportingInstitution[1]/ReportingInstitutionRefNum[1]", "MBS_CASINO_1"),
         ("ReportingInstitution[1]/ContactOfficerParticular[1]/Name[1]", "ANNA TEST"),
         ("AccountInformation[1]/Account[1]/AccNum[1]", "SGLO000032"),
         ("AccountInformation[1]/Account[1]/AccBalAmount[1]", "1900000.00"),
         ("EntityProfile[1]/Entity[1]/LegalName[1]", "GREAT GAMBLER"),
         ("EntityProfile[1]/Entity[1]/Identification[1]/IdNo[1]", "CUST00003"),
         ("EntityProfile[1]/Entity[2]/LegalName[1]", "SECOND PARTY"),
         ("SuspiciousReason[1]/SuspicionReason[1]", NARRATIVE)]
    return [f'xfa:data/STR[1]/{p} = {json.dumps(v)}' for p, v in f]


def page(lines):
    return [{"index": 0, "markdown": "\n".join(lines)}]


def digest(units):
    return hashlib.sha256(json.dumps(units, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# today's output (computed on the code before this task) for the fixture above
OFF_FORMS_ON_HASH = "b8f16b6b31a736f0523bf66fd1ff6c6fcb070cfeb5a12826e77471aef89df929"
OFF_FORMS_OFF_HASH = "9c9b68e696804c7db1251b2191f3136219c8dbb618a776a3f522999d65fd2816"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in (SWITCH, "V2_FORM_FIELDS", "V2_FIELD_PASSAGES"):
        monkeypatch.delenv(name, raising=False)


def units(monkeypatch, lines=None, on=True, **env):
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    if on:
        monkeypatch.setenv(SWITCH, "1")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return units_from_pages(page(lines or casino_lines()))


# FA-1
def test_switch_off_passages_are_byte_identical_to_today(monkeypatch):
    monkeypatch.setenv("V2_FORM_FIELDS", "1")
    assert digest(units_from_pages(page(casino_lines()))) == OFF_FORMS_ON_HASH
    monkeypatch.delenv("V2_FORM_FIELDS")
    assert digest(units_from_pages(page(casino_lines()))) == OFF_FORMS_OFF_HASH


def xfa_pdf(tmp_path, extra=0):
    """A tiny XFA PDF (made-up fields and one dropdown) built with pypdf."""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, StreamObject, TextStringObject

    def stream(xml):
        s = StreamObject()
        s.set_data(xml.encode())
        return s
    data = ('<xfa:datasets xmlns:xfa="http://www.xfa.org/schema/xfa-data/1.0/"><xfa:data><STR>'
            '<ReportingInstitution><InstitutionType>CASO</InstitutionType></ReportingInstitution></STR></xfa:data></xfa:datasets>')
    template = ('<template xmlns="http://www.xfa.org/schema/xfa-template/3.3/"><subform name="a"><field name="DropDown_Type">'
                '<bind match="dataRef" ref="$.InstitutionType"/></field></subform></template>')
    form = ('<form xmlns="http://www.xfa.org/schema/xfa-form/2.8/"><subform name="a"><field name="DropDown_Type">'
            '<items><text>Casino Operator</text>' + "".join(f"<text>Name {n}</text>" for n in range(extra))
            + '</items><items presence="hidden" save="1"><text>CASO</text>'
            + "".join(f"<text>C{n}</text>" for n in range(extra)) + '</items></field></subform></form>')
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    packets = ArrayObject()
    for name, xml in (("template", template), ("datasets", data), ("form", form)):
        packets += [TextStringObject(name), writer._add_object(stream(xml))]
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject({NameObject("/XFA"): packets})
    path = tmp_path / "f.pdf"
    with open(path, "wb") as out:
        writer.write(out)
    return path.read_bytes()


def test_form_pages_keep_choice_lists_out_of_the_page_text(tmp_path, monkeypatch):
    raw = xfa_pdf(tmp_path)
    monkeypatch.setenv(SWITCH, "1")
    pages = xfa.form_pages(raw)
    assert "xfa:choice" not in pages[0]["markdown"]
    assert pages[0]["xfa_choices"] == {"InstitutionType": {"CASO": "Casino Operator"}}
    assert "CASO (Casino Operator)" in "\n".join(u["text"] for u in units_from_pages(pages))
    monkeypatch.delenv(SWITCH)
    assert xfa.form_pages(raw) == [{"index": 0, "markdown": pages[0]["markdown"]}]


def test_a_large_choice_list_does_not_hit_the_observation_limit(tmp_path, monkeypatch):
    from semantic_pipeline_v2.mapped_evidence import map_pages
    from semantic_pipeline_v2.ocr import validated_pages
    sha = "a" * 64
    workspace = {"id": "w", "sources": [{"id": "w:source:s", "title": "F", "kind": "pdf", "citation": {"sha256": sha}},
                           {"id": "w:source:m", "citation": {"sha256": "b" * 64}}],
                 "knowledge": {"structured": {"modelSource": "w:source:m", "fields": [], "metrics": []}, "observations": [], "mappings": []}}
    raw = xfa_pdf(tmp_path, extra=4000)

    def count():
        pages = validated_pages({"model": "m", "pages": xfa.form_pages(raw)}, None)
        return len(map_pages(workspace, "w:source:s", sha, pages, kind="xfa_fields", source_pins={"w:source:s": sha})["observations"]), pages
    off, _ = count()
    monkeypatch.setenv(SWITCH, "1")
    on, pages = count()
    assert on == off
    assert len(pages[0]["xfa_choices"]["InstitutionType"]) == 4001   # the key survives page validation


# FA-2, FA-R10
def test_readable_field_units_keep_the_original_line(monkeypatch):
    out = units(monkeypatch)
    legal = next(u for u in out if 'LegalName[1] = "GREAT GAMBLER"' in u["text"] and "Entity[1]" in u["text"])
    lines = legal["text"].split("\n")
    assert legal["element"] == "field"
    assert lines[1] == "Entity profile › Entity 1 › Legal name: GREAT GAMBLER"
    assert lines[2] == 'xfa:data/STR[1]/EntityProfile[1]/Entity[1]/LegalName[1] = "GREAT GAMBLER"'
    second = next(u for u in out if "SECOND PARTY" in u["text"])
    assert "Entity profile › Entity 2 › Legal name: SECOND PARTY" in second["text"]
    refnum = next(u for u in out if "ReportingInstitutionRefNum" in u["text"])
    assert "Reporting institution › Reporting institution ref num: MBS_CASINO_1" in refnum["text"]


# FA-3, FA-R7
def test_every_field_of_a_record_starts_with_the_same_context_line(monkeypatch):
    fields = [u for u in units(monkeypatch) if u["element"] == "field" and u["text"].startswith("Form: ")]
    assert len(fields) == len(casino_lines()) - 1          # the narrative keeps its old shape
    first = {u["text"].split("\n")[0] for u in fields}
    assert len(first) == 1
    context = first.pop()
    assert "MBS_CASINO_1 (MBS CASINO 1)" in context and "CASO" in context and "STR" in context


# FA-4
def test_one_summary_unit_per_record_with_header_and_label_pattern_fields(monkeypatch):
    many = [f'xfa:data/R[{r}]/Group[1]/Field{n}Name[1] = "v{r}{n}"' for r in (1, 2) for n in range(40)]
    many += ['xfa:data/R[1]/Header[1]/FormType[1] = "T1"', 'xfa:data/R[2]/Header[1]/FormType[1] = "T2"',
             'xfa:data/R[1]/Group[1]/Other[1] = "x"']
    out = units(monkeypatch, many)
    summaries = [u for u in out if u["text"].startswith("Form summary: ")]
    assert len(summaries) == 2
    for s, tag in zip(summaries, ("T1", "T2")):
        body = s["text"].split("\n")
        assert tag in body[0] and "Other" not in s["text"]
        assert len(body) - 1 <= 30 + 4
    assert "v10" in summaries[0]["text"] and "v20" not in summaries[0]["text"]


def test_summary_of_the_casino_form_lists_the_legal_name(monkeypatch):
    summary = next(u for u in units(monkeypatch) if u["text"].startswith("Form summary: "))
    assert "Legal name: GREAT GAMBLER" in summary["text"]
    assert "Account balance amount" not in summary["text"] or "Acc bal amount: 1900000.00" in summary["text"]
    assert "casino" in summary["text"].lower() or "CASO" in summary["text"]


# FA-5, FA-R6
def test_a_code_is_expanded_only_from_the_forms_own_choice_list(monkeypatch):
    lines = casino_lines() + ['xfa:choice/InstitutionType/CASO = "Casino Operator"']
    text = "\n".join(u["text"] for u in units(monkeypatch, lines))
    assert "CASO (Casino Operator)" in text and "xfa:choice" not in text
    plain = "\n".join(u["text"] for u in units(monkeypatch, casino_lines()))
    assert "CASO" in plain and "Casino Operator" not in plain


def test_choice_lists_read_the_template_binds_and_the_form_items():
    template = b"""<template xmlns="http://www.xfa.org/schema/xfa-template/3.3/"><subform name="a">
      <field name="DropDown_Type"><bind match="dataRef" ref="$.InstitutionType"/><items/></field>
      <field name="Other"><bind match="dataRef" ref="$.Country"/></field></subform></template>"""
    form = b"""<form xmlns="http://www.xfa.org/schema/xfa-form/2.8/"><subform name="a">
      <field name="DropDown_Type"><items><text/><text>Casino Operator</text><text>Commercial Bank</text></items>
      <items presence="hidden" save="1"><text/><text>CASO</text><text>CBNK</text></items></field>
      <field name="Other"><items><text>One</text></items></field></subform></form>"""
    assert xfa.choice_lists(template, form) == {"InstitutionType": {"CASO": "Casino Operator", "CBNK": "Commercial Bank"}}
    assert xfa.choice_lists(b"<broken", form) == {}


REAL = Path(os.environ.get("V2_TEST_XFA_PDF", "/nonexistent"))   # optional: a local XFA finance PDF (not in the repository)


@pytest.mark.skipif(not REAL.exists(), reason="set V2_TEST_XFA_PDF to a local XFA finance PDF")
def test_the_finance_pdf_lists_its_institution_types(monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    page = xfa.form_pages(REAL.read_bytes())[0]
    assert "xfa:choice" not in page["markdown"] and page["xfa_choices"]["InstitutionType"]["CASO"] == "Casino Operator"
    monkeypatch.delenv(SWITCH)
    assert "xfa:choice" not in xfa.form_pages(REAL.read_bytes())[0]["markdown"]


# FA-6 and the reader fix
def chunks_of(out):
    return [{"text": u["text"]} for u in out]


def fields_of(chunks):
    return [(f["section"], f["label"], f["value"]) for f in labelled_fields(chunks)[1]]


def test_labelled_fields_reads_all_three_shapes_the_same(monkeypatch):
    lines = casino_lines()[:-1]
    block = [{"text": "\n".join(lines)}]
    spaced = [{"text": x.replace("xfa:data", "xfa: data", 1)} for x in lines]
    monkeypatch.setenv(SWITCH, "1")
    readable = chunks_of(units(monkeypatch, lines))
    want = fields_of(block)
    assert len(want) == len(lines) - 1 and want[0][1] == "FormType"   # a repeated label of one section keeps its first value (existing rule)
    assert fields_of(spaced) == want
    assert fields_of(readable) == want
    assert labelled_fields(readable)[0] == "STR"


def test_label_query_reads_a_readable_unit_like_the_original_line(monkeypatch):
    unit = next(u for u in units(monkeypatch) if "LegalName[1] = \"GREAT" in u["text"])
    original = 'xfa:data/STR[1]/EntityProfile[1]/Entity[1]/LegalName[1] = "GREAT GAMBLER"'
    assert label_query(unit["text"], "") == label_query(original, "xfa_fields") == ("LegalName", "STR EntityProfile Entity")


STATE = Path(os.environ.get("V2_TEST_FORM_LANCE", "/nonexistent"))   # optional: a read-only copy of a demo chunk index (Lance folder)


@pytest.mark.skipif(not STATE.exists(), reason="set V2_TEST_FORM_LANCE to a read-only copy of a demo chunk index")
@pytest.mark.parametrize("source,count", [("financial-services:source:cleaned_pdf_2", 317)])
def test_demo_passages_give_all_fields_in_both_shapes(monkeypatch, source, count):
    import lancedb
    rows = lancedb.connect(str(STATE)).open_table("chunks").search().where(f"source_id = '{source}'").limit(1000).select(
        ["order", "text"]).to_list()
    stored = sorted(rows, key=lambda r: r["order"])
    assert labelled_fields(stored)[1].__len__() == count        # today's `xfa: data/` cut
    original = [r["text"].replace("xfa: data/", "xfa:data/", 1) for r in stored]
    readable = units(monkeypatch, [x for x in original if x.startswith("xfa:data/")])
    assert len(labelled_fields(chunks_of(readable))[1]) == count


def test_search_for_casino_finds_the_context_and_summary_passages(tmp_path, monkeypatch):
    from test_chunk_index import KeywordEmbedder, REV1, SPACE
    index = chunk_index.ChunkIndex(tmp_path, SPACE)
    lines = casino_lines() + ['xfa:choice/InstitutionType/CASO = "Casino Operator"']
    index.ingest(scope="ds", source_id="ds:source:str", revision=REV1, units=units(monkeypatch, lines), kind="document",
                 embedder=KeywordEmbedder())
    for word in ("casino", "MBS CASINO 1"):
        rows = index.search(["ds"], word, None, limit=20)["rows"]
        assert rows and any(r["text"].startswith("Form summary: ") for r in rows), word


def test_form_to_table_values_are_found_in_the_spaced_cut_and_the_readable_passage(monkeypatch):
    from semantic_pipeline_v2.physical_mapping import _form_values
    template, columns = {"row_path": "xfa:data/STR[1]/EntityProfile[1]/Entity"}, {"LegalName": {}}
    spaced = [{"text": 'xfa: data/STR[1]/EntityProfile[1]/Entity[2]/LegalName[1] = "SECOND PARTY"'}]
    readable = chunks_of(units(monkeypatch))
    assert [v[2] for v in _form_values(template, columns, spaced).values()] == ["SECOND PARTY"]
    assert sorted(v[2] for v in _form_values(template, columns, readable).values()) == ["GREAT GAMBLER", "SECOND PARTY"]


# ---------------------------------------------------------------- review fixes (9 December 2026)

PLAIN = "Form: W-9 Request\nName: John Tan\nTaxpayer number: 12345\nCountry: Singapore"


@pytest.mark.parametrize("on", [False, True])
def test_i1_a_plain_chunk_that_starts_with_form_keeps_its_fields(monkeypatch, on):
    if on:
        monkeypatch.setenv(SWITCH, "1")
    assert len(labelled_fields([{"text": PLAIN, "chunk_id": "c"}])[1]) == 4
    assert xfa.original_line(PLAIN) is None and not xfa.is_readable(PLAIN)


@pytest.mark.parametrize("on", [False, True])
def test_i1_a_single_line_form_field_unit_is_unaffected(monkeypatch, on):
    if on:
        monkeypatch.setenv(SWITCH, "1")
    assert [(f["label"], f["value"]) for f in labelled_fields([{"text": "Form: X"}])[1]] == [("Form", "X")]


def test_i1_real_passages_are_still_readable(monkeypatch):
    out = units(monkeypatch)
    assert all(xfa.is_readable(u["text"]) for u in out if u["text"].startswith(("Form: ", "Form summary: ")))
    assert not xfa.is_readable("Form summary: Name: John")      # a summary needs its own marker too


@pytest.mark.parametrize("value,name,choices,want", [
    ("-500.00", "Amount", {}, "-500.00"), ("1234.50", "Amount", {}, "1234.50"), ("2024-01-15", "Date", {}, "2024-01-15"),
    ("AB-1234", "RefNum", {}, "AB-1234"), ("MBS_CASINO_1", "Ref", {}, "MBS_CASINO_1 (MBS CASINO 1)"),
    ("CASO", "InstitutionType", {}, "CASO"),
    ("CASO", "InstitutionType", {"InstitutionType": {"CASO": "Casino Operator"}}, "CASO (Casino Operator)")])
def test_i2_a_value_is_expanded_only_from_a_choice_list_or_as_a_code_with_a_letter_and_underscore(value, name, choices, want):
    assert xfa._shown(value, name, choices) == want


def test_m2_a_newline_or_tab_after_the_colon_is_not_a_field():
    from semantic_pipeline_v2.physical_mapping import _XFA_FIELD, _spaced
    ok = 'xfa: data/STR[1]/A[1]/B[1] = "v"'
    assert _XFA_FIELD.match(ok) and _XFA_FIELD.match(ok.replace(": ", ":"))
    for sep in ("\n", "\t"):
        assert not _XFA_FIELD.match(ok.replace(": ", ":" + sep))
        assert not __import__("re").match(_spaced("xfa:data/STR[1]/A[1]/B[1]"), "xfa:" + sep + "data/STR[1]/A[1]/B[1]")


def test_m6_choice_lines_are_never_passage_text_even_with_the_switch_off(monkeypatch):
    lines = casino_lines() + ['xfa:choice/InstitutionType/CASO = "Casino Operator"']
    plain = units_from_pages(page(lines))      # no V2_FORM_FIELDS, no switch: the stored page text of an older extraction
    assert not [u for u in plain if "xfa:choice" in u["text"]]
    for on in (False, True):      # the switch off first: the environment is clean until `units` sets it
        assert not [u for u in units(monkeypatch, lines, on=on) if "xfa:choice" in u["text"]], on


def test_m7_two_item_lists_need_exactly_one_save_flag():
    template = b"""<template xmlns="http://www.xfa.org/schema/xfa-template/3.3/"><subform name="a">
      <field name="D"><bind match="dataRef" ref="$.Kind"/></field></subform></template>"""
    def form(first, second):
        return (f'<form xmlns="http://www.xfa.org/schema/xfa-form/2.8/"><subform name="a"><field name="D">'
                f'<items{first}><text>Casino Operator</text></items><items{second}><text>CASO</text></items>'
                f'</field></subform></form>').encode()
    assert xfa.choice_lists(template, form("", ' save="1"')) == {"Kind": {"CASO": "Casino Operator"}}
    assert xfa.choice_lists(template, form("", "")) == {}
    assert xfa.choice_lists(template, form(' save="1"', ' save="1"')) == {}


# review fix M3 (9 December 2026): a malformed `xfa_choices` drops the key, not the page

@pytest.mark.parametrize("bad", [{"F": "x"}, {"F": {"a": 1}}, {"F": {"a": ["b"]}}, {"F": {str(i): "m" for i in range(20001)}}, [1]])
def test_m3_a_malformed_choice_key_is_dropped_and_the_page_kept(bad):
    from semantic_pipeline_v2 import ocr
    pages = ocr.validated_pages({"model": "m", "pages": [{"index": 0, "markdown": "t", "xfa_choices": bad}]}, None)
    assert pages[0]["markdown"] == "t" and "xfa_choices" not in pages[0]


def test_m3_a_valid_choice_key_is_kept():
    from semantic_pipeline_v2 import ocr
    good = {"F": {"a": "b"}}
    assert ocr.validated_pages({"model": "m", "pages": [{"index": 0, "markdown": "t", "xfa_choices": good}]}, None)[0]["xfa_choices"] == good


@pytest.mark.parametrize("bad", [{"F": "x"}, {"F": {"a": 1}}, "junk", [1]])
def test_m3_passage_units_ignore_a_malformed_choice_key(bad):
    lines = casino_lines()
    assert xfa.passage_units(lines, bad) == xfa.passage_units(lines, None)
