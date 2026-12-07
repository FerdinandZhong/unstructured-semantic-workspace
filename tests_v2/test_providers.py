"""Stage 2A (plan 2026-12-07): one place for provider addresses and the embedding space; defaults are the old values."""
import pytest

from semantic_pipeline_v2 import providers as p

OLD = {"chat": "https://api.mistral.ai/v1/chat/completions", "ocr": "https://api.mistral.ai/v1/ocr",
       "transcribe": "https://api.mistral.ai/v1/audio/transcriptions"}


def test_p1_defaults_are_the_old_addresses():
    assert {role: p.url(role, {}) for role in OLD} == OLD
    assert p.base_url("embed", {}) == "https://api.mistral.ai/v1" and p.sdk_server_url({}) is None


def test_p2_one_setting_moves_every_role():
    env = {"V2_PROVIDER_BASE_URL": "http://m:8000/v1/"}
    assert p.url("chat", env) == "http://m:8000/v1/chat/completions"
    assert p.url("ocr", env) == "http://m:8000/v1/ocr"
    assert p.url("transcribe", env) == "http://m:8000/v1/audio/transcriptions"
    assert p.sdk_server_url(env) == "http://m:8000"
    assert p.sdk_server_url({"V2_EMBED_BASE_URL": "https://e.example/api"}) == "https://e.example/api"


def test_p3_a_role_setting_wins():
    env = {"V2_PROVIDER_BASE_URL": "http://m:8000/v1", "V2_OCR_BASE_URL": "https://ocr.example/v1", "V2_CHAT_BASE_URL": " "}
    assert p.url("ocr", env) == "https://ocr.example/v1/ocr" and p.url("chat", env) == "http://m:8000/v1/chat/completions"


@pytest.mark.parametrize("bad", ["m:8000/v1", "ftp://m/v1", "http://m /v1", "http://m/v1?x=1", "http://m/v1#f", "http://"])
def test_p4_a_bad_address_is_refused(bad):
    with pytest.raises(ValueError) as error:
        p.url("chat", {"V2_PROVIDER_BASE_URL": bad})
    assert "V2_PROVIDER_BASE_URL" in str(error.value)
    with pytest.raises(ValueError) as error:
        p.url("ocr", {"V2_OCR_BASE_URL": bad})
    assert "V2_OCR_BASE_URL" in str(error.value)


def test_p4_an_unknown_role_is_refused():
    with pytest.raises(KeyError):
        p.url("vision", {})


def test_p8_embedding_model_and_dimension():
    assert (p.embed_model({}), p.embed_dimension({})) == ("mistral-embed", 1024)
    assert (p.embed_model({"V2_EMBED_MODEL": " bge-m3 "}), p.embed_dimension({"V2_EMBED_DIMENSION": "768"})) == ("bge-m3", 768)
    for bad in ("0", "-4", "1024.5", "many"):
        with pytest.raises(ValueError) as error:
            p.embed_dimension({"V2_EMBED_DIMENSION": bad})
        assert "V2_EMBED_DIMENSION" in str(error.value)


def test_p10_the_agent_model():
    assert p.agent_model("mistral:mistral-large-latest", {}) == "mistral:mistral-large-latest"
    assert p.agent_model("openai:x", {"V2_CHAT_BASE_URL": "http://m:8000/v1"}) == "openai:x"      # only mistral: models are rebuilt
    model = p.agent_model("mistral:mistral-large-latest", {"V2_CHAT_BASE_URL": "http://m:8000/v1", "MISTRAL_API_KEY": "k"})
    assert model.model_name == "mistral-large-latest" and "m:8000" in str(model.base_url)


class Capture:
    def __init__(self):
        self.urls = []

    def open(self, request, timeout=None):
        self.urls.append(request.full_url)
        raise OSError("captured")


def _chat_calls():
    from semantic_pipeline_v2.concept_catalog import DecisionChat
    from semantic_pipeline_v2.concept_induction import InductionChat
    from semantic_pipeline_v2.evidence_labeler import MistralLabeler
    from semantic_pipeline_v2.interpreter import MistralChat
    from semantic_pipeline_v2.talk_to_data import MistralInterpretation
    return [(MistralChat, lambda c: c.complete("s", "u")), (InductionChat, lambda c: c.complete("s", "u")),
            (DecisionChat, lambda c: c.complete("s", "u")), (MistralLabeler, lambda c: c.label([], [])),
            (MistralInterpretation, lambda c: c.choose("q", [{"title": "t", "definition": "d"}]))]


def _clear(monkeypatch, base):
    for name in ("V2_PROVIDER_BASE_URL", "V2_CHAT_BASE_URL", "V2_OCR_BASE_URL", "V2_TRANSCRIBE_BASE_URL", "V2_EMBED_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    if base:
        monkeypatch.setenv("V2_PROVIDER_BASE_URL", base)


@pytest.mark.parametrize("base", [None, "http://m:8000/v1"])
def test_p5_every_chat_call_site_uses_the_adapter(monkeypatch, base):
    _clear(monkeypatch, base)
    for cls, call in _chat_calls():
        seen = Capture()
        with pytest.raises(Exception):
            call(cls("k", opener=seen))
        assert seen.urls == [p.url("chat")], cls.__name__


@pytest.mark.parametrize("base", [None, "http://m:8000/v1"])
def test_p6_ocr_and_transcription_use_the_adapter(monkeypatch, base):
    from semantic_pipeline_v2.ocr import MistralOcr
    from semantic_pipeline_v2.transcribe import MistralTranscribe
    _clear(monkeypatch, base)
    seen = Capture()
    with pytest.raises(Exception):
        MistralOcr("k", opener=seen).process("a.png", "image/png", b"\x89PNG\r\n\x1a\nx", {})
    assert seen.urls == [p.url("ocr")]
    seen = Capture()
    with pytest.raises(Exception):
        MistralTranscribe("k", opener=seen)._post("a.wav", "audio/wav", b"x")
    assert seen.urls == [p.url("transcribe")]


def test_p7_the_embedding_client_gets_the_address(monkeypatch):
    import mistralai.client as sdk
    from semantic_pipeline_v2.chunk_index import MistralEmbedder
    made = []

    class Fake:
        def __init__(self, **kwargs):
            made.append(kwargs)
            self.embeddings = self

        def create(self, **kwargs):
            raise RuntimeError("captured")

    monkeypatch.setattr(sdk, "Mistral", Fake)
    monkeypatch.setattr("semantic_pipeline_v2.chunk_index.EMBED_BACKOFF", ())
    for env, expected in (({}, None), ({"V2_EMBED_BASE_URL": "http://m:8000/v1"}, "http://m:8000")):
        made.clear()
        for name in ("V2_EMBED_BASE_URL", "V2_PROVIDER_BASE_URL"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        with pytest.raises(RuntimeError):
            MistralEmbedder("k").embed(["x"])
        assert made[0].get("server_url") == expected and ("server_url" in made[0]) == (expected is not None)


def test_p9_another_dimension_is_refused_by_an_existing_index(tmp_path):
    from semantic_pipeline_v2 import chunk_index
    from semantic_pipeline_v2.core import EmbeddingSpace
    chunk_index.ChunkIndex(tmp_path, EmbeddingSpace("mistral-embed", "provider-alias", 1024, "chunk-retrieval"))
    before = sorted(str(f.relative_to(tmp_path)) for f in tmp_path.rglob("*") if f.is_file())
    with pytest.raises(ValueError):
        chunk_index.ChunkIndex(tmp_path, EmbeddingSpace("mistral-embed", "provider-alias", 768, "chunk-retrieval"))
    assert sorted(str(f.relative_to(tmp_path)) for f in tmp_path.rglob("*") if f.is_file()) == before


def test_ask_agents_are_built_through_the_adapter(monkeypatch):
    from pydantic_ai.models.test import TestModel
    from semantic_pipeline_v2.ask_agent import loop
    seen = []
    monkeypatch.setattr(p, "agent_model", lambda name: seen.append(name) or TestModel())
    loop._agents("mistral:m")
    loop._judge("mistral:m")
    loop._planner("mistral:m")
    assert seen == ["mistral:m"] * 4
    seen.clear()
    loop._judge(TestModel())                     # a model object is passed through unchanged
    assert seen == []


def test_p4_every_address_is_checked_at_start():
    assert p.check({}) is None and p.check({"V2_PROVIDER_BASE_URL": "http://m:8000/v1"}) is None
    with pytest.raises(ValueError) as error:
        p.check({"V2_TRANSCRIBE_BASE_URL": "m:8000"})
    assert "V2_TRANSCRIBE_BASE_URL" in str(error.value)
    import inspect
    from semantic_pipeline_v2 import workspace_server
    assert "providers.check()" in inspect.getsource(workspace_server.main)


def test_r10_check_names_a_bad_dimension():
    with pytest.raises(ValueError, match="V2_EMBED_DIMENSION"):
        p.check({"V2_EMBED_DIMENSION": "abc"})
