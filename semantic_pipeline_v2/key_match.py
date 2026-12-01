"""Key match cascade (V2_KEY_MATCH; plan docs/plans/2026-11-24-v2-link-groups-roles.md, "Key match cascade").

The model chooses, code decides. A value the model linked to a key definition is checked against that key column:
exactly, then normalised (no case, spaces, punctuation or leading zeros of a digit run), attached only when one key
value matches. A value linked to any other definition gets a key only when it holds a letter and a digit and matches
one value of one key domain of the whole model; a plain integer never does (too many coincidences). A key domain is a
primary-key column followed through declared relationships to the table whose primary key it is. Every outcome is a
note `{step, ...}`: `exact`, `normalised`, `unique_domain`, or `none` with a reason.
"""
import os
import re


def key_match_enabled():
    return os.environ.get("V2_KEY_MATCH", "").strip().lower() in ("1", "on", "true", "yes")


def norm(value):
    """CUST-00003, cust 3 -> cust3. Two digit runs stay apart: SG-Lo-00003-2 -> sglo3|2, never SGLO000032 (sglo32)."""
    joined = re.sub(r"[^0-9a-z|]", "", re.sub(r"(?<=\d)[^0-9a-z]+(?=\d)", "|", value.lower().replace("|", "")))
    return re.sub(r"(?<!\d)0+(?=\d)", "", joined)


def _index(entity_keys, table, column):
    """{normalised value: {values}} of one key column, built once per EntityKeys."""
    cache = entity_keys.__dict__.setdefault("_key_match_index", {})
    if (table, column) not in cache:
        index = {}
        for value in entity_keys.values(table, column):
            index.setdefault(norm(value), set()).add(value)
        cache[table, column] = index
    return cache[table, column]


def in_column(entity_keys, table, column, values, texts, *, exact=False):
    """Steps 2 and 3 for a link to the key column `table.column`: (key value or None, note). `values` are what the
    model wrote (stated value, entity text); `exact` (an identifier spoken in a recording) stops after step 2; `texts` feed today's passage scan, which counts as exact."""
    values, name = list(dict.fromkeys(v for v in values if v)), f"{table}.{column}"
    known = entity_keys.values(table, column)
    hit = next((v for v in values if v in known), None)
    if hit is None:
        hit = entity_keys.key_value(table, column, texts)
    if hit is not None:
        return hit, {"step": "exact", "key": f"{name}={hit}", "value": hit}
    found = {} if exact else {v: _index(entity_keys, table, column).get(norm(v), set()) for v in values if re.search(r"\d", v)}
    matches = set().union(*found.values())
    if len(matches) == 1:
        (key,) = matches
        return key, {"step": "normalised", "key": f"{name}={key}", "value": next(v for v, m in found.items() if m)}
    # ponytail: cascade step 4 (a yes/no judge for near misses) is not built; it would read `value` and `candidates` here
    note = {"step": "none", "reason": "several_matches" if matches else "not_in_column" if values else "no_value",
            **({"value": values[0]} if values else {}), "column": name}
    return None, {**note, "candidates": sorted(matches)} if matches else note


def domains(entity_keys):
    """Home key columns of the model: every key column followed to the table whose primary key it is."""
    cache = entity_keys.__dict__
    if "_key_match_domains" not in cache:
        cache["_key_match_domains"] = sorted({entity_keys._canon(t, c) for t, cols in entity_keys.keys.items() for c in cols})
    return cache["_key_match_domains"]


def unique_domain(entity_keys, value, *, exact=False):
    """The extra path for a value linked to a non-key definition: (key or None, note or None)."""
    if not (re.search(r"[A-Za-z]", value) and re.search(r"\d", value)):
        return None, None                                   # plain integers never use this path
    hits = sorted(f"{t}.{c}={v}" for t, c in domains(entity_keys)
                  for v in ({value} & entity_keys.values(t, c) or (not exact and _index(entity_keys, t, c).get(norm(value))) or ()))
    if len(hits) == 1:
        return hits[0], {"step": "unique_domain", "key": hits[0], "value": value}
    if not hits:
        return None, None
    several = len({h.split("=", 1)[0] for h in hits}) > 1
    return None, {"step": "none", "reason": "several_domains" if several else "several_matches", "value": value,
                  "candidates": hits}


def business_record(entity_keys, card, value):
    """V2_KEY_RECORDS: the record a stated identifier names, when the identifier's column is not the primary key but
    the value stands in exactly one row of its table; a note, or None."""
    table, column, key = card.get("dataset"), card.get("name"), entity_keys.single_key.get(card.get("dataset"))
    if card.get("kind") != "field" or card.get("role") != "identifier" or not value or not key or key == column \
            or (table, column) in entity_keys.parents:
        return None
    rows = [r for r in entity_keys.rows(table) if r.get(column) == value]
    if len(rows) != 1 or not rows[0].get(key):
        return None
    return {"step": "business_identifier", "key": f"{table}.{key}={rows[0][key]}", "value": value}
