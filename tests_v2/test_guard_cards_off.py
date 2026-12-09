"""V2_GUARD_CARDS_OFF: individual guard cards switched off by a setting (GC-1 to GC-7)."""
import json

from semantic_pipeline_v2 import admin_status, guardrails as g


class Guard:
    model = "guard-m"

    def __init__(self, *cards):
        self.reply, self.calls = json.dumps({"violations": [{"card": c, "why": "x"} for c in cards]}), []

    def complete(self, system, user):
        self.calls.append((system, user))
        return self.reply


def old_prompt(stage):      # the prompt exactly as built before the setting existed
    cards = {c["id"]: c["definition"] for c in g.CATALOG if c["stage"] == stage}
    return g.PROMPT + "\n".join(f"- {k}: {v}" for k, v in cards.items())


def test_gc1_unset_is_unchanged():
    for env in ({}, {"V2_GUARD_CARDS_OFF": ""}):
        a, b = Guard(), Guard()
        assert g.check_input(a, "q", env) == {"status": "ok", "violations": []}
        assert g.check_output(b, "answer", env) == {"status": "ok", "violations": []}
        assert a.calls[0][0] == old_prompt("input") and b.calls[0][0] == old_prompt("output")
    assert g.check_input(Guard("off_topic"), "q", {})["status"] == "flagged"


def test_gc2_off_topic_off():
    guard = Guard("off_topic")
    out = g.check_input(guard, "what's the name of the customer reported by casino operator", {"V2_GUARD_CARDS_OFF": "off_topic"})
    assert out == {"status": "ok", "violations": []}
    assert "off_topic" not in guard.calls[0][0] and "prompt_injection" in guard.calls[0][0]


def test_gc3_all_input_cards_off():
    ids = ",".join(c["id"] for c in g.CATALOG if c["stage"] == "input")
    env, guard = {"V2_GUARD_CARDS_OFF": ids}, Guard("prompt_injection")
    assert g.check_input(guard, "q", env) == {"status": "inactive", "violations": []} and guard.calls == []
    assert g.check_output(guard, "answer", env)["status"] == "ok" and len(guard.calls) == 1


def test_gc4_secret_leak_off_keeps_the_code_check():
    env = {"V2_GUARD_CARDS_OFF": "secret_leak", "MISTRAL_API_KEY": "sk-abcdefgh12345"}
    guard = Guard()
    out = g.check_output(guard, "the key is sk-abcdefgh12345", env)
    assert out["status"] == "blocked" and out["violations"][0]["card"] == "secret_leak" and guard.calls == []
    g.check_output(guard, "fine", env)
    assert "secret_leak" not in guard.calls[0][0] and "personal_data" in guard.calls[0][0]


def test_gc5_unknown_id_ignored_and_reported():
    env = {"V2_GUARD_CARDS_OFF": "foo"}
    guard = Guard()
    g.check_input(guard, "q", env)
    assert guard.calls[0][0] == old_prompt("input")
    out = admin_status.status({**env, "V2_GUARD_MODEL": "guard-m"}, guard)["guardrails"]
    assert out["unknown_cards"] == ["foo"] and all(c["state"] == "on" for c in out["cards"])


def test_gc6_spaces_and_case():
    env = {"V2_GUARD_CARDS_OFF": " Off_Topic , personal_data "}
    assert g.cards_off(env) == ({"off_topic", "personal_data"}, [])
    guard = Guard("off_topic", "personal_data")
    assert g.check_input(guard, "q", env)["status"] == "ok" and g.check_output(guard, "a", env)["status"] == "ok"


def test_gc7_admin_payload_shows_each_card():
    out = admin_status.status({"V2_GUARD_CARDS_OFF": "off_topic"}, Guard())["guardrails"]
    state = {c["id"]: (c["state"], c["applied"]) for c in out["cards"]}
    assert state["off_topic"] == ("off", False) and state["prompt_injection"] == ("on", True)
    assert out["unknown_cards"] == [] and [c["id"] for c in out["cards"]] == [c["id"] for c in g.CATALOG]
