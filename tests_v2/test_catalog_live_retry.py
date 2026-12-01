"""OF-49: the server's live build chat has no cache; an invalid model reply must be asked again and, when it stays
invalid, recorded as a failed unit. It must never stop the build with an AttributeError (27 November 2026)."""
import json

from semantic_pipeline_v2 import concept_catalog as cc, concept_induction as ci


class Fake:
    model, available = "fake", True

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0

    def complete(self, system, user):
        self.calls += 1
        return self.replies[min(self.calls, len(self.replies)) - 1]


def ask(fake, stats):
    chat = cc.RoutedChat(cc.Retrying(fake), cc.Retrying(fake))
    return ci.ask_checked(chat, "s", json.dumps({"task": "induce"}), lambda r: ci._check_concepts(r, {}), stats, "induce")


def test_invalid_reply_is_asked_again_then_recorded():
    fake, stats = Fake(['{"concepts": "bad"}']), {}
    assert ask(fake, stats) is None
    assert fake.calls == ci.INVALID_RETRIES + 1
    assert [f["task"] for f in stats["failed_items"]] == ["induce"]


def test_valid_second_reply_is_used():
    fake, stats = Fake(['{"concepts": "bad"}', '{"concepts": []}']), {}
    assert ask(fake, stats) == []
    assert fake.calls == 2 and "failed_items" not in stats
