"""Task P2 (3 December 2026): second improvement batch for the linking pipeline, cases P2-1 to P2-11.

One switch, V2_LINK_P2, off by default: `1` turns every item on, a comma list (`prose,cap,linekeys,verify`) only
those. The prose item extends the prose pass (V2_PROSE_PASS), so its tests set that switch first. Made-up passages and
tables; model replies are scripted test doubles. With V2_LINK_P2 off (and V2_LINK_FIXES on), passages, chunk ids,
links, keys and model requests are those of before the change (P2-10).
"""
from hashlib import sha256
import json

import pytest

from test_key_match import keys, tables
from test_link_groups import M, FakeMapper, Recorder, lk, reply
from test_link_fixes import HOSTS, PAGES, off_scenarios, passages
from test_ontology_foundation import write_foundation
from test_round3b_forms import SWITCHES
from semantic_pipeline_v2.evidence_links import EntityKeys, build_links, to_jsonl
from semantic_pipeline_v2.interpreter import Interpreter
from semantic_pipeline_v2.workspace import load_workspace

H = M + "Sales_SalesOrderHeader/"
D = M + "Sales_SalesOrderDetail/"
NAME, QTY = M + "Production_Product/Name", D + "OrderQty"
VALUES = {"2024-11-02": H + "OrderDate", "2024-11-20": H + "DueDate", "1,250.00": H + "SubTotal", "35.00": H + "Freight",
          "1,285.00": H + "TotalDue"}
IDS = list(VALUES.values())
ORDER = {"Sales_SalesOrderHeader": {"SalesOrderID": ["71774", "61210"]}}
LEFT = "no link holds yet: "


@pytest.fixture(scope="module")
def mfg():
    return load_workspace("manufacturing")


@pytest.fixture
def base(monkeypatch):
    """The hosts of P1 and the prose pass are on, V2_LINK_P2 is off; one worker, so requests keep their order."""
    for name in (*SWITCHES, "V2_LINK_FIXES", "V2_LINK_P2", "V2_LINK_VERIFY", "V2_RECORD_KEYS", "V2_CANDIDATE_VARIANT"):
        monkeypatch.delenv(name, raising=False)
    for name in (*HOSTS, "V2_PROSE_PASS", "V2_LINK_FIXES"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("V2_INTERPRET_WORKERS", "1")


class Rec(Recorder):
    """A scripted chat whose shortlist keeps the first five definitions (the test's own, in order)."""
    def complete(self, system, user):
        data = json.loads(user)
        if "definitions" in data:
            self.calls.append((system, user))
            return json.dumps({"ids": [d["id"] for d in data["definitions"]][:5]})
        return super().complete(system, user)


def model(values, answer="yes"):
    """Links each value of `values` the passage writes, in passage order; a repeated round links only the values its
    context lists as not linked yet. A verification gets `answer` (a dict: per definition id)."""
    def decide(d):
        if "claim" in d:
            said = answer.get(d["claim"]["definition"], "yes") if isinstance(answer, dict) else answer
            return json.dumps({"answer": said, "reason": "scripted"})
        p, context = d["passage"], d.get("context", "")
        if p.startswith("## "):
            return reply()
        wanted = context.split(LEFT, 1)[1] if LEFT in context else p
        found = sorted((p.index(v), v) for v in values if v in p and v in wanted)
        return reply(*[lk(values[v], v) for _, v in found])
    return decide


def build(mfg, folder, texts, ids, decide, foundation=None, kinds=None):
    texts = [texts] if isinstance(texts, str) else texts
    rows = [{"chunk_id": f"c{n}", "source_id": "src:doc", "source_revision": "a" * 64, "start_offset": n * 100,
             "end_offset": n * 100 + len(t), "page": 0, "text": t, "speaker": None,
             "element_kind": (kinds or {}).get(n)} for n, t in enumerate(texts)]
    chat = Rec(decide)
    links = build_links(mfg, rows, FakeMapper(mfg, ids), Interpreter(chat), EntityKeys(mfg, folder), title="Order",
                        source_kind="document", foundation=foundation)
    return links, chat


def linked(links):
    return {(k["definition_id"], k["stated_value"]) for k in links if k["definition_id"]}


def parts(links):
    return next((k["notes"]["proseParts"] for k in links if k["notes"].get("proseParts")), None)


def decisions(chat):
    return [u for _, u in chat.calls if "candidates" in json.loads(u)]


# ---------------------------------------------------------------- prose (items 1a rest, 1b)

PROSE = ("The order was placed on 2024-11-02 by **Northwind Cycles**. The subtotal is 1,250.00 USD and freight is "
         "35.00 USD. The total due of 1,285.00 USD is payable by 2024-11-20.")
LINES = "Order date 2024-11-02\nDue date 2024-11-20\nSubtotal 1,250.00 USD\nFreight 35.00 USD\nTotal due 1,285.00 USD"


def test_p2_1_a_prose_passage_with_six_mentions_is_cut_and_each_mention_is_linked_or_recorded_declined(
        base, mfg, tmp_path, monkeypatch):
    plain, _ = build(mfg, tables(tmp_path, ORDER), PROSE, IDS, model(VALUES))
    assert parts(plain) is None                                               # off: no part decisions recorded
    monkeypatch.setenv("V2_LINK_P2", "prose")
    got, chat = build(mfg, tables(tmp_path, ORDER), PROSE, IDS, model(VALUES))
    assert linked(got) == {(i, v) for v, i in VALUES.items()}
    found = parts(got)
    assert len(found) == 3 and [p["part"] for p in found][0].startswith("The order was placed")
    every = [m for p in found for m in p["linked"] + p["declined"]]
    assert sorted(every) == sorted([*VALUES, "Northwind Cycles"])             # each mention: linked or declined
    assert [m for p in found for m in p["declined"]] == ["Northwind Cycles"]
    assert len({k["chunk_id"] for k in got}) == 1                             # every link cites the whole passage
    print("P2-1 requests", len(chat.calls))


def test_p2_2_lines_without_full_stops_are_split_at_line_ends(base, mfg, tmp_path, monkeypatch):
    plain, _ = build(mfg, tables(tmp_path, ORDER), LINES, IDS, model(VALUES))
    assert len(linked(plain)) == 3                                            # off: one part, the cap of three
    monkeypatch.setenv("V2_LINK_P2", "prose")
    got, chat = build(mfg, tables(tmp_path, ORDER), LINES, IDS, model(VALUES))
    assert linked(got) == {(i, v) for v, i in VALUES.items()}
    assert [p["part"] for p in parts(got)] == LINES.split("\n")
    print("P2-2 requests", len(chat.calls))


GUARDED = ("Freight follows section 4.2 of the terms\nThe subtotal is 28,794.15 USD\nThe total due is 28,100.00 USD\n"
           "The order date is 2024-11-02\nThe due date is 2024-11-20")


def bad_reads(d):
    """Links a clause number and a part of two longer numbers, and the dates."""
    if "claim" in d:
        return json.dumps({"answer": "yes", "reason": "scripted"})
    p, out = d["passage"], []
    if "section 4.2" in p:
        out.append(lk(H + "Freight", "4.2"))
    if "28,794.15" in p or "28,100.00" in p:
        out.append(lk(H + "SubTotal", "28"))
    out += [lk(VALUES[v], v) for v in ("2024-11-02", "2024-11-20") if v in p]
    return reply(*out[:3])


def test_p2_3_a_clause_reference_and_a_part_of_a_number_still_get_no_link(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "prose")
    got, _ = build(mfg, tables(tmp_path, ORDER), GUARDED, IDS, bad_reads)
    assert parts(got) is not None                                             # the new pass asked the parts
    assert not [k for k in got if k["stated_value"] in ("4.2", "28")]
    assert (H + "DueDate", "2024-11-20") in linked(got)
    withdrawn = {w["rule"] for p in parts(got) for w in p.get("withdrawn", ())}
    assert {"value_is_a_reference", "value_is_part_of_a_number"} <= withdrawn


# ---------------------------------------------------------------- cap (item 1c)

FIVE = "The order of 2024-11-02 has subtotal 1250.00 and tax 100.00 and freight 35.00 and total due 1385.00 USD."
FIVE_LINKS = [(H + "OrderDate", "2024-11-02"), (H + "SubTotal", "1250.00"), (H + "TaxAmt", "100.00"),
              (H + "Freight", "35.00"), (H + "TotalDue", "1385.00")]


def five(d):
    if "claim" in d:
        return json.dumps({"answer": "yes", "reason": "scripted"})
    return reply(*[lk(i, v) for i, v in FIVE_LINKS])


def test_p2_4_five_mentions_keep_five_links_with_cap_and_at_most_three_with_prose_only(base, mfg, tmp_path, monkeypatch):
    ids = [i for i, _ in FIVE_LINKS]
    plain, _ = build(mfg, tables(tmp_path, ORDER), FIVE, ids, five)
    assert len(linked(plain)) == 3                                            # off: the cap of three
    monkeypatch.setenv("V2_LINK_P2", "cap")
    got, chat = build(mfg, tables(tmp_path, ORDER), FIVE, ids, five)
    assert linked(got) == set(FIVE_LINKS)
    assert "at most 5" in decisions(chat)[0] or "at most 5" in chat.calls[-1][0]
    monkeypatch.setenv("V2_LINK_P2", "prose")
    only, chat = build(mfg, tables(tmp_path, ORDER), FIVE, ids, five)
    assert len(linked(only)) <= 3
    print("P2-4 requests, prose only", len(chat.calls))


def test_p2_4_one_link_per_definition_is_kept_with_the_cap(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "cap")
    twice = lambda d: reply(*[lk(H + "SubTotal", v) for _, v in FIVE_LINKS])   # noqa: E731
    got, _ = build(mfg, tables(tmp_path, ORDER), FIVE, [H + "SubTotal"], twice)
    assert len(linked(got)) == 1


# ---------------------------------------------------------------- linekeys (section 1.4)

LINE_DATA = {**ORDER,
             "Production_Product": {"ProductID": ["707", "708"], "Name": ["Jersey, M", "Jersey, L"]},
             "Sales_SalesOrderDetail": {"SalesOrderID": ["71774", "71774", "61210"],
                                        "SalesOrderDetailID": ["110562", "110563", "110600"],
                                        "ProductID": ["707", "708", "707"], "OrderQty": ["4", "12", "4"],
                                        "UnitPrice": ["38.4900", "8.9900", "38.4900"]}}
LINE_DOC = ["Sales order 71774.", "## Lines · Row 1: Jersey, M | 4", "Product: Jersey, M", "Qty: 4",
            "## Lines · Row 2: Jersey, L | 12", "Product: Jersey, L", "Qty: 12"]
CELLS = {n: "field" for n in (2, 3, 5, 6)}
LINE_VALUES = {"Jersey, M": NAME, "Jersey, L": NAME, "4": QTY, "12": QTY}


def line_keys(links):
    """The line keys of the links of the table cells (the scripted model also reads "4" inside "71774")."""
    return {k["span"]["text"]: [x for x in keys(k) if x.startswith("Sales_SalesOrderDetail.")] for k in links
            if k["definition_id"] and not k["span"]["text"].startswith(("Sales order", "Delivery note"))}


def lines(mfg, tmp_path, doc=LINE_DOC, data=LINE_DATA):
    return build(mfg, tables(tmp_path, data), doc, [NAME, QTY], model(LINE_VALUES), kinds=CELLS)


def test_p2_5_each_line_row_gets_the_full_key_of_its_order_line_in_key_order(base, mfg, tmp_path, monkeypatch):
    assert all(v == [] for v in line_keys(lines(mfg, tmp_path)[0]).values())   # off: no line key
    monkeypatch.setenv("V2_LINK_P2", "linekeys")
    got, chat = lines(mfg, tmp_path)
    one = ["Sales_SalesOrderDetail.SalesOrderID=71774", "Sales_SalesOrderDetail.SalesOrderDetailID=110562"]
    two = ["Sales_SalesOrderDetail.SalesOrderID=71774", "Sales_SalesOrderDetail.SalesOrderDetailID=110563"]
    assert line_keys(got) == {"Product: Jersey, M": one, "Qty: 4": one, "Product: Jersey, L": two, "Qty: 12": two}
    note = next(k for k in got if k["span"]["text"] == "Qty: 4")["entity_keys"][-1]
    assert note["note"].startswith("looked up")
    print("P2-5 requests", len(chat.calls))


def test_p2_5_a_changed_quantity_matches_on_its_old_value(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "linekeys")
    doc = [*LINE_DOC[:3], "Qty: changes from 4 to 6", *LINE_DOC[4:]]
    got, _ = build(mfg, tables(tmp_path, LINE_DATA), doc, [NAME, QTY], model({**LINE_VALUES, "6": QTY}), kinds=CELLS)
    assert line_keys(got)["Product: Jersey, M"][-1] == "Sales_SalesOrderDetail.SalesOrderDetailID=110562"


def test_p2_6_two_child_rows_with_the_same_values_give_no_key(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "linekeys")
    detail = {c: [*v, v[0]] for c, v in LINE_DATA["Sales_SalesOrderDetail"].items()}
    detail["SalesOrderDetailID"][-1] = "110564"
    got, _ = lines(mfg, tmp_path, data={**LINE_DATA, "Sales_SalesOrderDetail": detail})
    assert line_keys(got)["Qty: 4"] == [] and line_keys(got)["Product: Jersey, M"] == []
    assert line_keys(got)["Qty: 12"][-1].endswith("=110563")                 # the other row is still one line


def test_p2_7_a_number_that_equals_a_key_by_chance_with_no_agreeing_row_gives_no_key(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "linekeys")
    doc = ["Sales order 61210.", "## Lines · Row 1: Jersey, L | 12", "Product: Jersey, L", "Qty: 12"]
    got, _ = build(mfg, tables(tmp_path, LINE_DATA), doc, [NAME, QTY], model(LINE_VALUES), kinds={2: "field", 3: "field"})
    assert all(v == [] for v in line_keys(got).values())
    unkeyed = ["Delivery note 5.", *LINE_DOC[1:]]                             # no keyed parent: nothing
    got, _ = lines(mfg, tmp_path, doc=unkeyed)
    assert all(v == [] for v in line_keys(got).values())


# ---------------------------------------------------------------- verify (cause 4)

DUE_TEXT = "Sales order 71774 is due on 2024-11-20."
SAME_TEXT = "Sales order 71774 has a subtotal of 120.00 and a total due of 120.00."


def verified(mfg, tmp_path, text, values, answer):
    return build(mfg, tables(tmp_path, ORDER), text, list(values.values()), model(values, answer),
                 foundation=write_foundation(tmp_path / "f"))


def test_p2_8_a_verification_no_on_an_offered_field_whose_value_is_written_keeps_the_link_flagged(
        base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    values = {"2024-11-20": H + "DueDate"}
    plain, _ = verified(mfg, tmp_path, DUE_TEXT, values, "no")
    assert not linked(plain) and plain[0]["notes"]["withdrawn"][0]["rule"] == "verify"   # off: withdrawn
    monkeypatch.setenv("V2_LINK_P2", "verify")
    got, chat = verified(mfg, tmp_path, DUE_TEXT, values, "no")
    [link] = [k for k in got if k["definition_id"]]
    assert (link["definition_id"], link["stated_value"]) == (H + "DueDate", "2024-11-20")
    assert [f["rule"] for f in link["notes"]["flag"]] == ["verify"]
    print("P2-8 requests", len(chat.calls))


def test_p2_9_a_verification_no_on_a_value_another_link_claims_withdraws_as_today(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    monkeypatch.setenv("V2_LINK_P2", "verify")
    sub, total = H + "SubTotal", H + "TotalDue"
    from semantic_pipeline_v2.definition_cards import load_cards
    cards = load_cards(mfg)
    values = {"subtotal of 120.00": sub, "total due of 120.00": total}

    def decide(d):   # both links state 120.00; the verification says no to the total only
        if "claim" in d:
            return json.dumps({"answer": "no" if d["claim"]["definition"] == cards[total]["context"] else "yes",
                               "reason": "scripted"})
        return reply(lk(sub, "120.00"), lk(total, "120.00"))
    got, chat = build(mfg, tables(tmp_path, ORDER), SAME_TEXT, list(values.values()), decide,
                      foundation=write_foundation(tmp_path / "f"))
    assert linked(got) == {(sub, "120.00")}                                   # the total is withdrawn
    assert sum('"claim"' in u for _, u in chat.calls) == 2                    # both were verified
    monkeypatch.delenv("V2_LINK_P2")
    plain, _ = build(mfg, tables(tmp_path, ORDER), SAME_TEXT, list(values.values()), decide,
                     foundation=write_foundation(tmp_path / "f"))
    assert to_jsonl(plain) == to_jsonl(got)                                   # as today


# ---------------------------------------------------------------- P2-10: the switch off changes nothing

OFF_DIGEST = "e59c0346f54786ea11fd287359e857f9bb68a01dfecc1e33ec5ba26f8245abb2"   # at base 70b29bf, before the change, V2_LINK_FIXES=1


def p2_scenarios(mfg, folder, monkeypatch):
    """Links and requests of every P2 fixture, and the P1 identity scenarios, with the switch as it is set."""
    out = [off_scenarios(mfg, folder / "p1")]
    runs = [(PROSE, IDS, model(VALUES), None, None, ""), (LINES, IDS, model(VALUES), None, None, ""),
            (GUARDED, IDS, bad_reads, None, None, ""), (FIVE, [i for i, _ in FIVE_LINKS], five, None, None, ""),
            (LINE_DOC, [NAME, QTY], model(LINE_VALUES), CELLS, None, ""),
            (DUE_TEXT, [H + "DueDate"], model({"2024-11-20": H + "DueDate"}, "no"), None, "f", "flag")]
    for n, (texts, ids, decide, kinds, found, verify) in enumerate(runs):
        monkeypatch.setenv("V2_LINK_VERIFY", verify)
        (folder / f"r{n}").mkdir()
        data = LINE_DATA if kinds else ORDER
        links, chat = build(mfg, tables(folder / f"r{n}", data), texts, ids, decide, kinds=kinds,
                            foundation=write_foundation(folder / f"r{n}" / "f") if found else None)
        out += [to_jsonl(links), json.dumps(chat.calls, ensure_ascii=False)]
    monkeypatch.delenv("V2_LINK_VERIFY")
    out += [json.dumps(passages(page), ensure_ascii=False, sort_keys=True) for page in (*PAGES, PROSE, LINES, GUARDED)]
    return sha256("\n".join(out).encode()).hexdigest()


def test_p2_10_with_the_switch_off_passages_ids_links_keys_and_requests_are_those_of_before(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_RECORD_KEYS", "1")
    (tmp_path / "p1").mkdir()
    assert p2_scenarios(mfg, tmp_path, monkeypatch) == OFF_DIGEST


# ---------------------------------------------------------------- P2-11: each item alone

def outcomes(mfg, folder, monkeypatch):
    """What each item changes, read on its own fixture: prose parts, five links, a line key, a kept link."""
    import os
    (folder / "a").mkdir(), (folder / "b").mkdir(), (folder / "c").mkdir(), (folder / "d").mkdir()
    prose = parts(build(mfg, tables(folder / "a", ORDER), LINES, IDS, model(VALUES))[0]) is not None
    cap = len(linked(build(mfg, tables(folder / "b", ORDER), FIVE, [i for i, _ in FIVE_LINKS], five)[0])) == 5
    keyed = any(line_keys(lines(mfg, folder / "c")[0]).values())
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    kept = bool(linked(verified(mfg, folder / "d", DUE_TEXT, {"2024-11-20": H + "DueDate"}, "no")[0]))
    monkeypatch.delenv("V2_LINK_VERIFY")
    assert "V2_LINK_VERIFY" not in os.environ
    return {"prose": prose, "cap": cap, "linekeys": keyed, "verify": kept}


@pytest.mark.parametrize("item", ["prose", "cap", "linekeys", "verify"])
def test_p2_11_each_item_alone_changes_only_its_own_behaviour(base, mfg, tmp_path, monkeypatch, item):
    (tmp_path / "off").mkdir(), (tmp_path / "on").mkdir()
    off = outcomes(mfg, tmp_path / "off", monkeypatch)
    assert not any(off.values())
    monkeypatch.setenv("V2_LINK_P2", item)
    assert outcomes(mfg, tmp_path / "on", monkeypatch) == {name: name == item for name in off}


def test_p2_11_the_switch_reads_one_all_and_a_list(monkeypatch):
    from semantic_pipeline_v2.link_measures import p2
    for value, want in (("", set()), ("1", {"prose", "cap", "linekeys", "verify"}), ("cap, verify", {"cap", "verify"}),
                        ("0", set()), ("prose", {"prose"})):
        monkeypatch.setenv("V2_LINK_P2", value)
        assert {i for i in ("prose", "cap", "linekeys", "verify") if p2(i)} == want, value


# ---------------------------------------------------------------- fix round 1 (review I-1, I-2, I-3, M-7)

def asked_passages(chat):
    return [json.loads(u)["passage"] for u in decisions(chat)]


def test_fix1_i1_a_part_whose_mentions_the_passage_decision_already_linked_is_not_asked(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "prose")
    got, chat = build(mfg, tables(tmp_path, ORDER), PROSE, IDS, model(VALUES))
    held = "The subtotal is 1,250.00 USD and freight is 35.00 USD."   # round 0 links both values of this part
    assert held in [p["part"] for p in parts(got)]
    assert held not in asked_passages(chat)
    assert linked(got) == {(i, v) for v, i in VALUES.items()}


def test_fix1_i2_the_hint_reaches_the_decision_but_not_the_verification(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_VERIFY", "flag")
    monkeypatch.setenv("V2_LINK_P2", "prose")
    plain = model(VALUES)

    def shy(d):   # 1,285.00 is linked only when a hinted round names it
        if "claim" not in d and LEFT not in d.get("context", "") and "1,285.00" in d["passage"]:
            return plain({**d, "context": LEFT + "; ".join(v for v in VALUES if v != "1,285.00")})
        return plain(d)
    got, chat = build(mfg, tables(tmp_path, ORDER), PROSE, IDS, shy)
    assert (H + "TotalDue", "1,285.00") in linked(got)
    users = [json.loads(u) for _, u in chat.calls]
    assert any(LEFT in u.get("context", "") for u in users if "candidates" in u)   # the decision reads the hint
    claims = [u for u in users if "claim" in u]
    assert any(c["claim"]["value"] == "1,285.00" for c in claims)
    assert not [c for c in claims if LEFT in c["context"]]                         # the verification does not


def test_fix1_i3_with_all_items_a_mention_left_after_the_first_decision_is_asked_and_recorded(
        base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "1")
    got, chat = build(mfg, tables(tmp_path, ORDER), PROSE, IDS, model(VALUES))   # 6 mentions, cap 6: one left
    assert linked(got) == {(i, v) for v, i in VALUES.items()}
    assert [m for p in parts(got) for m in p["declined"]] == ["Northwind Cycles"]
    assert len(asked_passages(chat)) == 3            # the passage, its first part, that part with the hint
    held, chat = build(mfg, tables(tmp_path, ORDER), LINES, IDS, model(VALUES))   # every mention linked: no call more
    assert len(linked(held)) == 5 and len(asked_passages(chat)) == 1 and parts(held) is None
    print("fix1 I-3 requests", len(chat.calls))


R = M + "Production_WorkOrderRouting/"
ROUTING = {"Production_WorkOrder": {"WorkOrderID": ["13", "14"]},
           "Production_WorkOrderRouting": {"WorkOrderID": ["13", "13", "14"], "ProductID": ["747", "747", "747"],
                                           "OperationSequence": ["1", "6", "1"], "PlannedCost": ["92.25", "36.75", "92.25"]}}
ROUTING_DOC = ["Work order 13.", "## Steps · Row 1: 92.25", "Planned cost: 92.25", "## Steps · Row 2: 36.75",
               "Planned cost: 36.75"]


def test_fix1_m7_a_routing_step_gets_its_three_column_key_in_key_order(base, mfg, tmp_path, monkeypatch):
    monkeypatch.setenv("V2_LINK_P2", "linekeys")
    got, _ = build(mfg, tables(tmp_path, ROUTING), ROUTING_DOC, [R + "PlannedCost"],
                   model({"92.25": R + "PlannedCost", "36.75": R + "PlannedCost"}), kinds={2: "field", 4: "field"})
    found = {k["span"]["text"]: [x for x in keys(k) if x.startswith("Production_WorkOrderRouting.")]
             for k in got if k["definition_id"]}
    step = "Production_WorkOrderRouting.{}"
    assert found == {"Planned cost: 92.25": [step.format(c) for c in ("WorkOrderID=13", "ProductID=747", "OperationSequence=1")],
                     "Planned cost: 36.75": [step.format(c) for c in ("WorkOrderID=13", "ProductID=747", "OperationSequence=6")]}


# ---------------------------------------------------------------- fix round 2 (re-review N-1, and the list shortlist)

@pytest.mark.parametrize("offer", [IDS, None], ids=["form", "list"])
def test_fix2_n1_hinted_list_item_parts_are_decided_with_their_hint(base, mfg, tmp_path, monkeypatch, offer):
    """Two hinted list-item parts (a batchable form pair with an offer, or a list run without one) are each asked with
    their hint: no request of the hinted round lacks it, so none repeats an unhinted request."""
    from semantic_pipeline_v2.evidence_links import interpret_items
    from test_link_groups import FakeMapper
    monkeypatch.setenv("V2_AMENDMENTS", "1")
    monkeypatch.setenv("V2_LINK_P2", "prose")
    monkeypatch.setenv("V2_CANDIDATE_VARIANT", "two_step")
    items = [{"text": f"- Freight {v}", "context": "Order", "hint": f"Values of this part that {LEFT}{v}",
              "element_kind": "text", "source_kind": "document",
              **({"offer": offer, "foundation": {}} if offer else {})} for v in ("35.00", "1,250.00")]

    def decide(d):
        if "passages" in d:
            return json.dumps({"passages": [{"id": x["id"], "interpretation": "x", "links": [], "dropped": []}
                                            for x in d["passages"]]})
        return model(VALUES)(d)
    chat = Rec(decide)
    interpret_items(FakeMapper(mfg, IDS), Interpreter(chat), EntityKeys(mfg, tables(tmp_path, ORDER)), items)
    assert chat.calls and all(LEFT in u for _, u in chat.calls)
