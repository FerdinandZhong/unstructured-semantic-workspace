"""Where each provider call goes (plan 2026-12-07 stage 2A). One base address per role; with nothing set every role
uses the Mistral address the code has always used. An address is checked before use and never holds a credential.

  V2_PROVIDER_BASE_URL     every role, for example http://host:8000/v1 (an OpenAI-compatible server)
  V2_CHAT_BASE_URL         chat only        V2_OCR_BASE_URL          OCR only
  V2_TRANSCRIBE_BASE_URL   transcription    V2_EMBED_BASE_URL        embeddings
  V2_EMBED_MODEL, V2_EMBED_DIMENSION        the embedding space; a changed space needs a new index
"""
import os
from urllib.parse import urlsplit

DEFAULT_BASE = "https://api.mistral.ai/v1"
ROLES = {"chat": "V2_CHAT_BASE_URL", "ocr": "V2_OCR_BASE_URL", "transcribe": "V2_TRANSCRIBE_BASE_URL",
         "embed": "V2_EMBED_BASE_URL"}
PATHS = {"chat": "/chat/completions", "ocr": "/ocr", "transcribe": "/audio/transcriptions"}
COMMON = "V2_PROVIDER_BASE_URL"


def _checked(name, value):
    parts = urlsplit(value)
    if (parts.scheme not in ("http", "https") or not parts.netloc or parts.query or parts.fragment
            or any(c.isspace() for c in value) or "@" in parts.netloc):
        raise ValueError(f"{name} must be an http or https address with no query, fragment, space or credential")
    return value.rstrip("/")


def base_url(role, env=os.environ):
    """The base address of a role: its own setting, else the common one, else the default."""
    for name in (ROLES[role], COMMON):
        value = (env.get(name) or "").strip()
        if value:
            return _checked(name, value)
    return DEFAULT_BASE


def check(env=os.environ):
    """Raise ValueError for a bad address or embedding dimension setting; called once at server start so it never waits for a first call."""
    for role in ROLES:
        base_url(role, env)
    embed_dimension(env)


def url(role, env=os.environ):
    return base_url(role, env) + PATHS[role]


def sdk_server_url(env=os.environ):
    """The address for the embeddings SDK client, which adds /v1 itself; None keeps the SDK's own default."""
    base = base_url("embed", env)
    if base == DEFAULT_BASE:
        return None
    return base[:-3] if base.endswith("/v1") else base


def embed_model(env=os.environ):
    return (env.get("V2_EMBED_MODEL") or "").strip() or "mistral-embed"


def embed_dimension(env=os.environ):
    raw = (env.get("V2_EMBED_DIMENSION") or "").strip()
    if not raw:
        return 1024
    if not raw.isdigit() or int(raw) < 1:
        raise ValueError("V2_EMBED_DIMENSION must be a positive whole number")
    return int(raw)


def agent_model(name, env=os.environ):
    """The model an Ask agent is built with: the name as it is, unless a chat address is set and the name is a
    `mistral:` one; then the same model on that address."""
    base = base_url("chat", env)
    if base == DEFAULT_BASE or not name.startswith("mistral:"):
        return name
    from pydantic_ai.models.mistral import MistralModel
    from pydantic_ai.providers.mistral import MistralProvider
    return MistralModel(name.split(":", 1)[1], provider=MistralProvider(
        api_key=(env.get("MISTRAL_API_KEY") or "").strip() or None, base_url=base[:-3] if base.endswith("/v1") else base))
