"""Admin switch per guard card (plan 2026-12-09, GA-1 to GA-7). Offline: fake guard, private PostgreSQL."""
import json

from semantic_pipeline_v2 import ask_actions, guardrails as g
from semantic_pipeline_v2.workspace import review_database
from test_catalog_graph import pg_bin, session
from test_original_text import Running

SECRET = "sk-fake-abcdefgh12345"   # a fake value: the public-export scan accepts it


class Guard:
    model = "guard-m"

    def __init__(self, *cards):
        self.reply, self.calls = json.dumps({"violations": [{"card": c, "why": "x"} for c in cards]}), []

    def complete(self, system, user):
        self.calls.append(system)
        return self.reply


def card(out, name):
    return next(c for c in out["guardrails"]["cards"] if c["id"] == name)


def ask(run, guard, text="q"):
    run.server.guard = guard
    return ask_actions.guarded_answer(run.server, text, "d", lambda: {"summary": "fine"})


def toggle(run, name, on, headers=None, **kw):
    return run.call("POST", "/api/admin/guard-cards", {"card": name, "on": on}, headers=headers, **kw)


def test_ga1_no_choice_follows_the_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_GUARD_CARDS_OFF", "off_topic")
    with review_database(tmp_path / "state", pg_bin()) as db, Running(db, tmp_path) as run:
        out = run.call("GET", "/api/admin/status")[1]
        assert (card(out, "off_topic")["state"], card(out, "off_topic")["source"]) == ("off", "setting")
        assert (card(out, "prompt_injection")["state"], card(out, "prompt_injection")["source"]) == ("on", "default")
        guard = Guard()
        ask(run, guard)
        assert "off_topic" not in guard.calls[0] and "prompt_injection" in guard.calls[0]


def test_ga2_admin_turns_a_card_off(tmp_path, monkeypatch):
    monkeypatch.delenv("V2_GUARD_CARDS_OFF", raising=False)
    with review_database(tmp_path / "state", pg_bin()) as db, Running(db, tmp_path) as run:
        status, out = toggle(run, "off_topic", False)
        assert status == 200
        c = card(out, "off_topic")
        assert (c["state"], c["source"], c["changedBy"]) == ("off", "admin", "admin") and c["changedAt"].endswith("Z")
        guard = Guard("off_topic")
        assert ask(run, guard)["guardrails"]["input"]["status"] == "ok" and "off_topic" not in guard.calls[0]


def test_ga3_admin_turns_on_a_card_the_setting_turned_off(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_GUARD_CARDS_OFF", "off_topic")
    with review_database(tmp_path / "state", pg_bin()) as db, Running(db, tmp_path) as run:
        out = toggle(run, "off_topic", True)[1]
        assert (card(out, "off_topic")["state"], card(out, "off_topic")["source"]) == ("on", "admin")
        guard = Guard("off_topic")
        assert ask(run, guard)["guardrails"]["input"]["status"] == "flagged" and "off_topic" in guard.calls[0]


def test_ga4_access_and_body_rules(tmp_path):
    with review_database(tmp_path / "state", pg_bin()) as db, Running(db, tmp_path) as run:
        assert toggle(run, "nope", False)[0] == 400
        for body in ({}, {"card": "off_topic"}, {"card": "off_topic", "on": "yes"}, {"card": "off_topic", "on": 0},
                     {"card": "off_topic", "on": True, "x": 1}, ["off_topic"], {"card": ["off_topic"], "on": True}):
            assert run.call("POST", "/api/admin/guard-cards", body)[0] == 400, body
        assert toggle(run, "off_topic", False, headers={"Content-Type": "text/plain"})[0] == 400
        port = run.server.server_port
        assert toggle(run, "off_topic", False, headers={"Origin": "http://evil.example"})[0] == 403
        assert toggle(run, "off_topic", False, headers={"Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "cross-site"})[0] == 403
        assert card(run.call("GET", "/api/admin/status")[1], "off_topic")["state"] == "on"      # nothing was stored
        assert toggle(run, "off_topic", False, headers={"Cookie": ""})[0] == 401
        reader = session(run.call, "finance_reader")       # a new session replaces the admin's: last
        assert toggle(run, "off_topic", False, headers=reader)[0] == 403


def test_ga5_survives_a_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("V2_GUARD_CARDS_OFF", raising=False)
    with review_database(tmp_path / "state", pg_bin()) as db:
        with Running(db, tmp_path) as run:
            toggle(run, "harmful_content", False)
        with Running(db, tmp_path) as run:
            c = card(run.call("GET", "/api/admin/status")[1], "harmful_content")
            assert (c["state"], c["source"]) == ("off", "admin")
            guard = Guard()
            ask(run, guard)
            assert "harmful_content" not in guard.calls[0]


def test_ga6_secret_leak_off_keeps_the_code_check(tmp_path, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", SECRET)
    with review_database(tmp_path / "state", pg_bin()) as db, Running(db, tmp_path) as run:
        assert toggle(run, "secret_leak", False)[0] == 200
        guard = Guard()
        run.server.guard = guard
        out = ask_actions.guarded_answer(run.server, "q", "d", lambda: {"summary": f"key {SECRET}"})
        assert out["guardrails"]["output"]["violations"][0]["card"] == "secret_leak" and out["status"] == "refused"
        ask(run, guard)
        assert "secret_leak" not in guard.calls[-1]


def test_ga7_all_input_cards_off(tmp_path, monkeypatch):
    monkeypatch.delenv("V2_GUARD_CARDS_OFF", raising=False)
    with review_database(tmp_path / "state", pg_bin()) as db, Running(db, tmp_path) as run:
        for c in g.CATALOG:
            if c["stage"] == "input":
                toggle(run, c["id"], False)
        guard = Guard("prompt_injection")
        assert ask(run, guard)["guardrails"]["input"] == {"status": "inactive", "violations": []}
        assert len(guard.calls) == 1 and "prompt_injection" not in guard.calls[0]       # only the output check called the guard


# ---------------------------------------------------------------- review fix M3 (9 December 2026)

class BrokenStore:
    def sql(self, *_a, **_k):
        raise RuntimeError("password=hunter2 down")


def test_m3_an_unreadable_store_fails_open_logs_a_warning_and_is_flagged_in_the_status(monkeypatch, caplog):
    import logging
    from semantic_pipeline_v2 import admin_status, guard_cards
    monkeypatch.setenv("V2_GUARD_CARDS_OFF", "off_topic")
    with caplog.at_level(logging.WARNING):
        chosen = guard_cards.choices(BrokenStore())
    assert chosen == {} and getattr(chosen, "unavailable", False)
    assert any("guard card" in r.getMessage().lower() for r in caplog.records)
    assert "hunter2" not in caplog.text                   # no secret from the error text
    out = admin_status.status({"V2_GUARD_CARDS_OFF": "off_topic"}, None, chosen)
    assert out["guardrails"]["choicesUnavailable"] is True
    assert card(out, "off_topic")["state"] == "off"       # the setting still decides
    assert "choicesUnavailable" not in admin_status.status({}, None, {})["guardrails"]
    assert guard_cards.choices(None) == {} and not getattr(guard_cards.choices(None), "unavailable", False)
