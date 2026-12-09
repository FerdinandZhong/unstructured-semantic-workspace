"""The admin's on/off choice per guard card, kept in the workspace's PostgreSQL. A stored choice beats V2_GUARD_CARDS_OFF;
a card with no stored row follows the setting. Read on each check (one small query), so a change applies to the next question."""
import json
import logging

log = logging.getLogger(__name__)

DDL = """CREATE TABLE IF NOT EXISTS v2_guard_cards (
    card text PRIMARY KEY, off boolean NOT NULL, changed_by text NOT NULL, changed_at timestamptz NOT NULL DEFAULT now()
);"""
_READ = """SELECT COALESCE(jsonb_object_agg(card, jsonb_build_object('off', off, 'by', changed_by,
    'at', to_char(changed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'))), '{}'::jsonb) FROM v2_guard_cards"""


class Unavailable(dict):
    """Empty choices because the store could not be read (the setting then decides); the admin status says so."""
    unavailable = True


def choices(store):
    """{card: {off, by, at}}; empty without a store or when it cannot be read (the setting then decides, and a warning
    is logged with the exception type only, never its text)."""
    if store is None:
        return {}
    try:
        value = json.loads(store.sql(_READ))
    except Exception as error:  # noqa: BLE001 - an unreadable store never stops a question
        log.warning("The guard card choices could not be read (%s); the V2_GUARD_CARDS_OFF setting decides.", type(error).__name__)
        return Unavailable()
    return value if isinstance(value, dict) else {}


def save(store, card, off, user_id):
    store.sql("""INSERT INTO v2_guard_cards VALUES (:'card', :'off'::boolean, :'by', now())
        ON CONFLICT (card) DO UPDATE SET off = EXCLUDED.off, changed_by = EXCLUDED.changed_by, changed_at = EXCLUDED.changed_at;""",
              card=card, off="true" if off else "false", by=user_id)
