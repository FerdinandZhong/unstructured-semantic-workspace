"""Paused Ask runs (plan A6): one Postgres table keyed by a conversation id and the principal. A run that ends in a
clarification or a write preview is stored here; the reply continues it from the table, never from what the browser
sends. A run is read only by the principal that stored it, and only once; entries expire (V2_ASK_RUN_TTL seconds)."""
import json
import os

TABLE = """CREATE TABLE IF NOT EXISTS v2_ask_runs (
    conversation text NOT NULL, principal text NOT NULL, dataset text NOT NULL, state jsonb NOT NULL,
    expires_at timestamptz NOT NULL, PRIMARY KEY (conversation, principal));"""


def _ttl():
    return int(os.environ.get("V2_ASK_RUN_TTL", "1800"))


def save(db, conversation, principal, dataset, state, ttl=None):
    """Store the paused run (replacing an earlier one of the same conversation and principal); drop expired runs."""
    db.sql(TABLE + """
        DELETE FROM v2_ask_runs WHERE expires_at <= now();
        INSERT INTO v2_ask_runs VALUES (:'conversation', :'principal', :'dataset', :'state'::jsonb,
                                        now() + make_interval(secs => :'ttl'::int))
        ON CONFLICT (conversation, principal) DO UPDATE SET dataset = EXCLUDED.dataset, state = EXCLUDED.state,
                                                            expires_at = EXCLUDED.expires_at;""",
           conversation=conversation, principal=principal, dataset=dataset,
           state=json.dumps(state, ensure_ascii=False, default=str), ttl=_ttl() if ttl is None else ttl)


def take(db, conversation, principal, dataset):
    """The stored run of this conversation for this principal and dataset, removed as it is read; None when there is
    none, it expired, or it belongs to another principal."""
    out = db.sql(TABLE + """
        DELETE FROM v2_ask_runs WHERE conversation = :'conversation' AND principal = :'principal'
            AND dataset = :'dataset' AND expires_at > now()
        RETURNING state;""", conversation=conversation, principal=principal, dataset=dataset)
    return json.loads(out) if out else None
