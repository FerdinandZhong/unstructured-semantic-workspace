"""Task A1 of docs/plans/2026-12-09-v2-doc-db-summaries.md: the Ask loop tool `read_form` (FA-7, FA-8, FA-9, FA-R9 for
the tool). Fake chunk index and scripted model; no network. Names are synthetic."""
import json

import pytest
from pydantic_ai.models.function import FunctionModel

from semantic_pipeline_v2.ask_agent import loop
from semantic_pipeline_v2.ask_agent.tools import Session
from semantic_pipeline_v2.evidence_links import EntityKeys
from semantic_pipeline_v2.workspace import load_workspace
from test_ask_agent_loop import OK, Script, understood
from test_answer_plan import FIN

CASINO, BANK = "form-casino", "form-bank"
FIELDS = [
    ("Header[1]/FormType[1]", "STR"),
    ("ReportingInstitution[1]/InstitutionType[1]", "CASO"),
    ("ReportingInstitution[1]/ReportingInstitutionRefNum[1]", "MBS_CASINO_1"),
    ("EntityProfile[1]/Entity[1]/LegalName[1]", "GREAT GAMBLER"),
    ("EntityProfile[1]/Entity[1]/Nationality[1]", "SG"),
    ("EntityProfile[2]/Entity[2]/LegalName[1]", "SECOND PARTY"),
]
BANK_FIELDS = [("Header[1]/FormType[1]", "STR"), ("ReportingInstitution[1]/InstitutionType[1]", "CBNK"),
               ("EntityProfile[1]/Entity[1]/LegalName[1]", "PLAIN BANK CLIENT")]


def line(path, value, space=False):
    return f'xfa:{" " if space else ""}data/STR[1]/{path} = "{value}"'


def rows_block(source, fields):          # shape 1: the old text block, `xfa:data/...` lines in one chunk
    return [{"chunk_id": f"{source}-0", "source_id": source, "order": 0, "text": "\n".join(line(p, v) for p, v in fields)}]


def rows_spaced(source, fields):         # shape 2: today's cut, one `xfa: data/...` chunk per line
    return [{"chunk_id": f"{source}-{i}", "source_id": source, "order": i, "text": line(p, v, True)}
            for i, (p, v) in enumerate(fields)]


def rows_units(source, fields):          # shape 3: what V2_XFA_PASSAGES stores, from the real `xfa.passage_units`
    from semantic_pipeline_v2 import xfa
    units = xfa.passage_units([line(p, v) for p, v in fields])
    return [{"chunk_id": f"{source}-{i}", "source_id": source, "order": i, "text": u["text"]} for i, u in enumerate(units)]


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def search(self, datasets, query, vector, exclude_sources=(), limit=20):
        return {"rows": [r for r in self.rows if r["source_id"] not in exclude_sources][:limit], "mode": "keyword"}

    def read(self, dataset, source_id):
        return [r for r in self.rows if r["source_id"] == source_id]


def session(rows, withheld=(), masked=None, question="What is the name of the customer reported by the casino operator?"):
    ws = load_workspace(FIN)
    ws = {**ws, "sources": [*ws["sources"], *({"id": s, "title": f"Report {s}", "kind": "synthetic-document"}
                                              for s in dict.fromkeys(r["source_id"] for r in rows))]}
    who = {"id": "p", "role": "viewer", "datasets": [FIN], "withheld": list(withheld)}
    return Session(question, ws, who, database=None, chunks=Rows(rows), links=lambda: [], entity_keys=EntityKeys(ws),
                   masked=masked)


def flat(out):
    return [(f["group"], f["label"], f["value"]) for f in out["fields"]]


EXPECTED = [("Header", "Form type", "STR"), ("Reporting institution", "Institution type", "CASO"),
            ("Reporting institution", "Reporting institution ref num", "MBS_CASINO_1"),
            ("Entity profile › Entity", "Legal name", "GREAT GAMBLER"),
            ("Entity profile › Entity", "Nationality", "SG"),
            ("Entity profile 2 › Entity 2", "Legal name", "SECOND PARTY")]


# ---------------------------------------------------------------- FA-7: the three shapes give one field list

@pytest.mark.parametrize("make", [rows_block, rows_spaced, rows_units])
def test_fa7_read_form_gives_the_same_fields_for_each_stored_shape(make):
    s = session(make(CASINO, FIELDS))
    out = s.call("read_form", document=CASINO)
    assert "error" not in out, out
    assert sorted(flat(out)) == sorted(EXPECTED), flat(out)
    assert out["form"] == "STR" and "cut" not in out
    for f in out["fields"]:     # the ids are passage ids the loop can read and cite
        assert s.call("read_passage", passage_id=f["id"]).get("text"), f


def test_fa7_the_document_may_be_named_by_its_title():
    s = session(rows_spaced(CASINO, FIELDS))
    assert "error" not in s.call("read_form", document=f"Report {CASINO}")


def test_fa7_more_than_80_fields_are_cut_and_the_reply_says_so_the_name_fields_come_first():
    many = [(f"Group[1]/Item{i}[1]", f"v{i}") for i in range(120)] + [("Entity[1]/LegalName[1]", "LAST NAME")]
    out = session(rows_spaced(CASINO, many)).call("read_form", document=CASINO)
    assert len(out["fields"]) == 80 and "cut" in out and "121" in out["cut"], out
    assert ("LAST NAME" in [f["value"] for f in out["fields"]]), "a label ending in Name is kept before the cut"


def test_fa7_a_long_value_continued_in_the_next_chunk_is_one_field():
    rows = [{"chunk_id": "a", "source_id": CASINO, "order": 0, "text": 'xfa:data/STR[1]/Reason[1]/Text[1] = "The customer'},
            {"chunk_id": "b", "source_id": CASINO, "order": 1, "text": " moved funds quickly."}]
    out = session(rows).call("read_form", document=CASINO)
    assert flat(out) == [("Reason", "Text", "The customer moved funds quickly.")], out


def _cut(*pieces):
    rows = [{"chunk_id": f"c{i}", "source_id": CASINO, "order": i,
             "text": (('xfa:data/STR[1]/Reason[1]/Text[1] = "' if i == 0 else "") + piece)} for i, piece in enumerate(pieces)]
    return flat(session(rows).call("read_form", document=CASINO))


def test_fa7_review_a_value_cut_inside_a_word_is_not_given_a_space():
    assert _cut("The cust", 'omer moved funds."') == [("Reason", "Text", "The customer moved funds.")]


def test_fa7_review_the_overlap_the_splitter_repeats_is_removed():
    assert _cut("The customer moved fu", 'customer moved funds quickly."') == [("Reason", "Text", "The customer moved funds quickly.")]
    assert _cut("a b c d e f g h i j k l m n o p", 'g h i j k l m n o p q r s t."') == [("Reason", "Text", "a b c d e f g h i j k l m n o p q r s t.")]


def test_fa7_review_a_cut_inside_an_escaped_quote_still_decodes():
    assert _cut('He said \\', '"hello\\" now."') == [("Reason", "Text", 'He said "hello" now.')]
    assert _cut('He said \\"', 'hello\\" now."') == [("Reason", "Text", 'He said "hello" now.')]


def test_fa7_a_document_that_is_no_form_and_an_unknown_name_are_errors():
    rows = rows_spaced(CASINO, FIELDS) + [{"chunk_id": "m", "source_id": "memo", "order": 0, "text": "Plain memo."}]
    s = session(rows)
    assert "error" in s.call("read_form", document="memo")
    assert "error" in s.call("read_form", document="no-such-form")


# ---------------------------------------------------------------- FA-8: access

def test_fa8_a_withheld_form_is_never_listed_named_or_read():
    rows = rows_spaced(CASINO, FIELDS) + rows_spaced(BANK, BANK_FIELDS)
    s = session(rows, withheld=[BANK])
    listed = s.call("read_form")
    assert [f["document"] for f in listed["forms"]] == [CASINO], listed
    s.call("read_form", document=BANK)
    shown = json.dumps([listed, s.outputs, s.trace[:1]])
    assert "PLAIN BANK CLIENT" not in shown and "CBNK" not in shown and f"Report {BANK}" not in shown, shown
    again = s.call("read_form", document=BANK)
    assert "error" in again and "PLAIN BANK CLIENT" not in json.dumps(again) and "CBNK" not in json.dumps(again)
    assert "PLAIN BANK CLIENT" not in json.dumps(s.outputs)


def test_fa8_the_list_shows_the_header_fields_of_each_form_and_at_most_20_forms():
    rows = rows_spaced(CASINO, FIELDS)
    listed = session(rows).call("read_form")
    head = {h["label"]: h["value"] for h in listed["forms"][0]["header"]}
    assert listed["forms"][0]["form"] == "STR" and head["Institution type"] == "CASO", listed
    assert head["Reporting institution ref num"] == "MBS_CASINO_1" and "Legal name" not in head, head
    many = [r for i in range(25) for r in rows_spaced(f"f{i}", FIELDS[:2])]
    assert len(session(many).call("read_form")["forms"]) == 20


def test_fa8_a_masked_value_is_masked_in_the_reply():
    fields = [("Entity[1]/IdNumber[1]", "S1234567D"), ("Entity[1]/AccNum[1]", "SGLO000032")]
    out = session(rows_spaced(CASINO, fields), masked=lambda v: v.replace("SGLO000032", "SG***032")).call(
        "read_form", document=CASINO)
    text = json.dumps(out)
    assert "S1234567D" not in text and "SGLO000032" not in text and "SG***032" in text, text


# ---------------------------------------------------------------- FA-9: the casino question in the loop

class Seen(Script):
    def __call__(self, messages, info):
        if self.steps and callable(self.steps[0]):      # a step that needs the passage ids the session handed out
            self.steps[0] = self.steps[0]()
        self.tools = sorted(set(getattr(self, "tools", ())) | {t.name for t in info.function_tools})
        self.prompt = getattr(self, "prompt", "") + " ".join(str(getattr(m, "instructions", "")) + str(m) for m in messages)
        return super().__call__(messages, info)


def run_loop(monkeypatch, rows, steps, on=True):
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    if on:
        monkeypatch.setenv("V2_ASK_READ_FORM", "1")
    else:
        monkeypatch.delenv("V2_ASK_READ_FORM", raising=False)
    s = session(rows)
    script = Seen(*steps)
    q = s.heard[0]
    return s, script, loop.run(s, q, [], model=FunctionModel(script))


def test_fa9_the_casino_question_is_answered_from_the_form_in_four_calls_at_most(monkeypatch):
    rows = rows_spaced(CASINO, FIELDS) + rows_spaced(BANK, BANK_FIELDS)
    box = {}

    def answer():
        pid = next(i for i, (_, c) in box["s"].passages.items() if c == f"{CASINO}-3")      # the Legal name field
        return ("answer", {"value_from": pid, "value": "GREAT GAMBLER", "sentence": "The customer is GREAT GAMBLER.",
                           "facts": [], "assumed": [], "citations": [{"passage_id": pid, "quote": "GREAT GAMBLER"}]})
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    monkeypatch.setenv("V2_ASK_READ_FORM", "1")
    s = box["s"] = session(rows)
    script = Seen(understood(kind="document", concepts=["legal name"]), ("tool", "read_form", {}),
                  ("tool", "read_form", {"document": CASINO}), answer, OK)
    out = loop.run(s, s.heard[0], [], model=FunctionModel(script))
    assert "read_form" in script.tools
    assert out["kind"] == "answer" and "GREAT GAMBLER" in json.dumps(out), out
    assert len(s.trace) <= 4 and [t["tool"] for t in s.trace].count("read_form") == 2, s.trace      # the gate's own look-up is one
    assert out["citations"] and "GREAT GAMBLER" in json.dumps(out["citations"]), out


# ---------------------------------------------------------------- switch off: the tool list and the prompts are today's

def test_the_switch_off_leaves_no_read_form_tool_and_no_prompt_text(monkeypatch):
    steps = [understood(kind="document", concepts=["legal name"]), ("refuse", {"reason": "x"})]
    _, off, _ = run_loop(monkeypatch, rows_spaced(CASINO, FIELDS), steps, on=False)
    assert "read_form" not in off.tools and "read_form" not in off.prompt
    steps = [understood(kind="document", concepts=["legal name"]), ("refuse", {"reason": "x"})]
    _, on, _ = run_loop(monkeypatch, rows_spaced(CASINO, FIELDS), steps, on=True)
    assert "read_form" in on.tools
    assert sorted(set(on.tools) - {"read_form"}) == off.tools


def test_the_default_cap_of_read_form_is_3(monkeypatch):
    monkeypatch.setenv("V2_ASK_AGENT_CAPS", "search_passages=2")
    s = session(rows_spaced(CASINO, FIELDS))
    for i in range(3):
        s.call("read_form", document=CASINO if i % 2 == 0 else f"Report {CASINO}")
    fourth = s.call("read_form")
    assert "error" in fourth and "limit" in fourth["error"], fourth


# ---------------------------------------------------------------- review fixes (9 December 2026)

ESCAPED = [("Entity[1]/LegalName[1]", 'Café \\"Zed\\" Pte'), ("Entity[1]/Address[1]", "1 Road\\nLevel 2")]


@pytest.mark.parametrize("make", [rows_block, rows_spaced, rows_units])
def test_i3_values_are_decoded_a_quote_and_a_line_break_read_as_themselves(make):
    out = session(make(CASINO, ESCAPED)).call("read_form", document=CASINO)
    assert [f["value"] for f in out["fields"]] == ['Café "Zed" Pte', "1 Road\nLevel 2"], out


def test_i3_a_value_continued_in_the_next_chunk_is_decoded_after_joining():
    rows = [{"chunk_id": "a", "source_id": CASINO, "order": 0, "text": 'xfa:data/STR[1]/Reason[1]/Text[1] = "He said \\"go\\" and'},
            {"chunk_id": "b", "source_id": CASINO, "order": 1, "text": ' left.\\nDone."'}]       # the space is in the stored text: the join adds none
    assert flat(session(rows).call("read_form", document=CASINO)) == [("Reason", "Text", 'He said "go" and left.\nDone.')]


def test_i3_the_summary_passage_of_a_readable_form_is_no_field():
    out = session(rows_units(CASINO, FIELDS)).call("read_form", document=CASINO)
    assert len(out["fields"]) == len(FIELDS), out


@pytest.mark.parametrize("value", ["false", "off", "no", "0", "FALSE", ""])
def test_m1_read_form_is_off_for_every_off_spelling(monkeypatch, value):
    monkeypatch.setenv("V2_ASK_READ_FORM", value)
    assert loop._read_form_on() is False


@pytest.mark.parametrize("value", ["1", "on", "true", "yes", "ON"])
def test_m1_read_form_is_on_for_the_on_spellings(monkeypatch, value):
    monkeypatch.setenv("V2_ASK_READ_FORM", value)
    assert loop._read_form_on() is True


# captured before the review fixes: the instructions the loop sends with the switch off
OFF_INSTRUCTIONS_HASH = "25faccf9dd3e3438f5a1a92ffb8c0a79c733024e3560f24055bdece5487536ed"


def test_the_switch_off_instructions_are_byte_identical_to_before(monkeypatch):
    import hashlib

    class Instructions(Seen):
        def __call__(self, messages, info):
            self.ins = sorted({str(getattr(m, "instructions", "")) for m in messages})
            return super().__call__(messages, info)
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    monkeypatch.delenv("V2_ASK_READ_FORM", raising=False)
    s = session(rows_spaced(CASINO, FIELDS))
    script = Instructions(understood(kind="document", concepts=["legal name"]), ("refuse", {"reason": "x"}))
    loop.run(s, s.heard[0], [], model=FunctionModel(script))
    assert hashlib.sha256("\n".join(script.ins).encode()).hexdigest() == OFF_INSTRUCTIONS_HASH


# ---------------------------------------------------------------- the understand step sees the readable forms (9 December 2026)

OFF_UNDERSTAND_SHA = "9faf3f3c432d14333090c56c549ec52bef4e2f4d84fd361d78c2e51423d82489"   # captured before the change


def _first_request(script):
    """The understand step's instructions and user prompt: the first request the scripted model got."""
    msgs = script.seen[0]
    return str(getattr(msgs[0], "instructions", "")), "".join(str(p.content) for m in msgs for p in m.parts if p.part_kind == "user-prompt")


def test_u1_with_the_switch_on_the_understand_prompt_lists_the_forms_and_a_clear_reply_reads_one(monkeypatch):
    rows = rows_spaced(CASINO, [*FIELDS[:2], ("ReportingInstitution[1]/InstitutionName[1]", "Casino Operator")]) + rows_spaced(BANK, BANK_FIELDS)
    steps = [understood(kind="document", concepts=["legal name"]), ("tool", "read_form", {"document": CASINO}), ("refuse", {"reason": "x"})]
    s, script, _ = run_loop(monkeypatch, rows, steps, on=True)
    instructions, prompt = _first_request(script)
    assert "readable_forms" in prompt and "Casino Operator" in prompt and "CASO" in prompt, prompt
    assert "readable_forms" in instructions
    assert [t["tool"] for t in s.trace].count("read_form") == 1, s.trace       # the model's call; the listing is no tool call of the run


def test_u2_a_withheld_form_is_not_in_the_understand_prompt(monkeypatch):
    monkeypatch.setenv("V2_ASK_READ_FORM", "1")
    monkeypatch.setenv("V2_ASK_PLAN", "0")
    s = session(rows_spaced(CASINO, FIELDS) + rows_spaced(BANK, BANK_FIELDS), withheld=[BANK])
    script = Seen(understood(kind="document", concepts=["x"]), ("refuse", {"reason": "x"}))
    loop.run(s, s.heard[0], [], model=FunctionModel(script))
    _, prompt = _first_request(script)
    assert CASINO in prompt and "CBNK" not in prompt and f"Report {BANK}" not in prompt and "PLAIN BANK CLIENT" not in prompt, prompt


def test_u3_the_switch_off_prompts_are_unchanged(monkeypatch):
    import hashlib
    steps = [understood(kind="document", concepts=["legal name"]), ("refuse", {"reason": "x"})]
    s, script, _ = run_loop(monkeypatch, rows_spaced(CASINO, FIELDS), steps, on=False)
    instructions, prompt = _first_request(script)
    assert hashlib.sha256(loop.UNDERSTAND.encode()).hexdigest() == OFF_UNDERSTAND_SHA
    assert instructions == loop.UNDERSTAND and prompt == json.dumps({"question": s.heard[0], "earlier_turns": []}, ensure_ascii=False)
    assert s.trace == [] or all(t["tool"] != "read_form" for t in s.trace)


# ---------------------------------------------------------------- review fixes I1, I2, M1 (9 December 2026)

def test_i1_a_failing_listing_leaves_the_run_standing_and_readable_forms_out_of_the_prompt(monkeypatch):
    def boom(self, document=None, quiet=False):
        if quiet:
            raise ValueError("secret detail")
        return {}
    monkeypatch.setattr(Session, "read_form", boom)
    steps = [understood(kind="document", concepts=["x"]), ("refuse", {"reason": "x"})]
    s, script, out = run_loop(monkeypatch, rows_spaced(CASINO, FIELDS), steps, on=True)
    assert isinstance(out, dict)
    assert "readable_forms" not in _first_request(script)[1]


def test_i2_the_quiet_listing_registers_no_passage_id(monkeypatch):
    steps = [understood(kind="document", concepts=["x"]), ("refuse", {"reason": "x"})]
    s, script, _ = run_loop(monkeypatch, rows_spaced(CASINO, FIELDS), steps, on=True)
    assert "readable_forms" in _first_request(script)[1] and s.passages == {}


def test_i2_the_first_search_after_the_listing_returns_p1(monkeypatch):
    s = session(rows_spaced(CASINO, FIELDS))
    s.read_form(quiet=True)
    assert s.passages == {}
    s.read_form()
    assert "P1" in s.passages


def test_m1_a_long_header_value_is_cut_in_the_understand_prompt(monkeypatch):
    from semantic_pipeline_v2 import xfa
    long = "Z" * 5000
    rows = rows_spaced(CASINO, [("ReportingInstitution[1]/InstitutionName[1]", long)])
    steps = [understood(kind="document", concepts=["x"]), ("refuse", {"reason": "x"})]
    s, script, _ = run_loop(monkeypatch, rows, steps, on=True)
    prompt = _first_request(script)[1]
    assert "Z" * xfa.LONG_VALUE in prompt and "Z" * (xfa.LONG_VALUE + 1) not in prompt
