"""V2_VALUE_COVERAGE (9 December 2026): the decision prompts ask for one link per stated value, up to six. Off by default:
the prompts, the link cap and the method tag are then the ones of today. Replies are scripted test doubles."""
import json
from hashlib import sha256

import pytest

from semantic_pipeline_v2 import interpreter as ip
from semantic_pipeline_v2.interpreter import CachedChat, ChatCache, Interpreter
from test_round3b_forms import DATA, FORM, IDS, PAIRS, batches, mfg, one_each, run, stated, tables, write_foundation  # noqa: F401
from test_link_groups import lk
from test_ontology_foundation import SUB

SYSTEM_SHA = "e0d84a2db073c00a5158ddac0f0bdc972fc5dac4d36085c7f52e9cc44c4c1ff4"   # SYSTEM before the change
BATCH_SHA = "997c80d429aeec1f81d68c6d2b3bbe7c175879a3fafadf195e5a0b96b3dcb570"    # BATCH_SYSTEM before the change
OLD = ("Most passages need zero or one link. Use two or three links, at most three, only when the passage states "
       "separate facts that different candidates record, for example a quantity and a price in one clause. ")


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv("V2_VALUE_COVERAGE", raising=False)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("V2_VALUE_COVERAGE", "1")


class Chat:
    available, model = True, "scripted"

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def complete(self, system, user, sample=0):
        self.calls.append((system, user))
        return self.answer


CARDS = [{"id": f"d{n}", "context": f"definition {n}"} for n in range(1, 9)]
PASSAGE = "Order 1001 and PO 2002 were signed on 2023-02-28, quantity 5, price 6, tax 7, fee 8."


def many(n, dup=False):
    ids = [f"d{k}" for k in range(1, n + 1)]
    links = [{"definition_id": i, "relation": "is_about", "stated_value": None, "unit": None, "period": None,
              "entity": None, "reason": "r"} for i in ids]
    if dup:
        links.insert(1, dict(links[0]))
    return json.dumps({"interpretation": "Several values.", "links": links})


def decide(answer):
    return Interpreter(Chat(answer)).interpret(PASSAGE, "ctx", CARDS)


def test_vc1_off_prompts_are_today_text(off):
    assert sha256(ip.SYSTEM.encode()).hexdigest() == SYSTEM_SHA and sha256(ip.BATCH_SYSTEM.encode()).hexdigest() == BATCH_SHA
    chat = Chat(many(1))
    Interpreter(chat).interpret(PASSAGE, "ctx", CARDS)
    assert chat.calls[0][0] == ip.SYSTEM and OLD in ip.SYSTEM


def test_vc2_on_prompts_carry_the_coverage_rule(on):
    chat = Chat(many(1))
    Interpreter(chat).interpret(PASSAGE, "ctx", CARDS)
    system = chat.calls[0][0]
    for text, base in ((system, ip.SYSTEM), (Interpreter(chat).batch_system(), ip.BATCH_SYSTEM)):
        assert "at most three" not in text and "one link per stated value" in text and "up to six" in text
        assert text.replace(ip.COVERAGE_RULE, OLD) == base      # outside the replaced sentence, nothing changes


def test_vc3_five_links_kept_on_three_off(on, monkeypatch):
    assert len(decide(many(5))["links"]) == 5
    monkeypatch.delenv("V2_VALUE_COVERAGE")
    got = decide(many(5))
    assert len(got["links"]) == 3 and got["dropped"] == ["link 4: over the limit of 3 links", "link 5: over the limit of 3 links"]


def test_vc4_seven_links_keep_six(on):
    got = decide(many(7))
    assert len(got["links"]) == 6 and got["dropped"] == ["link 7: over the limit of 6 links"]


def test_vc5_duplicate_candidate_still_dropped(on):
    got = decide(many(3, dup=True))
    assert [k["definition_id"] for k in got["links"]] == ["d1", "d2", "d3"] and got["dropped"] == ["link 2: duplicate definition"]


def test_vc6_batched_form_one_call_each_passage_checked_alone(on, mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "8")
    data = tables(tmp_path, DATA)
    got, chat = run(mfg, data, FORM, IDS, one_each(PAIRS), foundation=f, kind="field")
    assert len(chat.calls) == 1 and "up to six" in chat.calls[0][0] and "at most three" not in chat.calls[0][0]
    assert stated(got) == sorted(PAIRS)

    def crossed(d):
        out = json.loads(one_each(PAIRS)(d))
        out["passages"][0]["links"] = [lk(SUB, "713.796")]
        return json.dumps(out)
    got, _ = run(mfg, data, FORM, IDS, crossed, foundation=f, kind="field")
    first = [k for k in got if k["chunk_id"] == "c0"]
    assert not any(k["definition_id"] for k in first)
    assert first[0]["notes"]["withdrawn"][0]["rule"] == "batch_value_not_in_passage"


def test_vc7_method_tag_names_the_switch(mfg, tmp_path, monkeypatch):
    f = write_foundation(tmp_path / "f")
    monkeypatch.setenv("V2_FORM_BATCH", "8")
    data = tables(tmp_path, DATA)
    tags = {}
    for name, value in (("off", None), ("on", "1")):
        monkeypatch.delenv("V2_VALUE_COVERAGE", raising=False)
        if value:
            monkeypatch.setenv("V2_VALUE_COVERAGE", value)
        got, _ = run(mfg, data, FORM, IDS, one_each(PAIRS), foundation=f, kind="field")
        tags[name] = {k["method"] for k in got}
    assert all("coverage-v1" in m for m in tags["on"]) and not any("coverage" in m for m in tags["off"])
    assert {m.replace("+coverage-v1", "") for m in tags["on"]} == tags["off"]


def test_vc8_cache_keys_differ_between_on_and_off(tmp_path, monkeypatch):
    class Live:
        model = "scripted"
        def __init__(self): self.calls = 0
        def complete(self, system, user):
            self.calls += 1
            return many(1)
    live = Live()
    chat = CachedChat(ChatCache(tmp_path), live)
    monkeypatch.delenv("V2_VALUE_COVERAGE", raising=False)
    Interpreter(chat).interpret(PASSAGE, "ctx", CARDS)
    monkeypatch.setenv("V2_VALUE_COVERAGE", "1")
    Interpreter(chat).interpret(PASSAGE, "ctx", CARDS)
    assert live.calls == 2                       # the second prompt text is another key: no reply is shared
    Interpreter(chat).interpret(PASSAGE, "ctx", CARDS)
    assert live.calls == 2                       # the same prompt is served from the cache
