"""Read populated data from an already verified, allowlisted XFA source."""

from collections import Counter
from io import BytesIO
import json
import os
import re

from defusedxml.ElementTree import fromstring
from pypdf import PdfReader


XFA_DATA = "{http://www.xfa.org/schema/xfa-data/1.0/}"


def field_lines(packet):
    root = fromstring(packet, forbid_dtd=True)
    data = root.find(XFA_DATA + "data")
    if root.tag != XFA_DATA + "datasets" or data is None:
        raise ValueError("The PDF has no populated XFA data packet.")

    def walk(parent, prefix):
        positions = Counter()
        for child in parent:
            name = child.tag.rsplit("}", 1)[-1]
            positions[name] += 1
            path = f"{prefix}/{name}[{positions[name]}]"
            if len(child):
                yield from walk(child, path)
            elif child.text and child.text.strip():
                # A field always occupies one line even when its value contains line breaks.
                yield f"{path} = {json.dumps(child.text, ensure_ascii=False)}"

    lines = list(walk(data, "xfa:data"))
    if not lines:
        raise ValueError("The XFA form has no populated fields.")
    return lines


def form_pages(raw: bytes) -> list[dict]:
    """Return one logical field listing. Its index has no physical page meaning.
    With V2_XFA_PASSAGES the page also carries `xfa_choices` ({field: {saved: shown}}, see `choice_lists`), a key
    apart from the markdown: the lists are large and must not become evidence lines. `passage_units` reads it."""
    reader = PdfReader(BytesIO(raw), strict=False)
    form = reader.trailer["/Root"].get("/AcroForm")
    packets = form.get_object().get("/XFA") if form else None
    packets = packets.get_object() if packets is not None else None
    if isinstance(packets, list) and len(packets) % 2 == 0:
        datasets = [stream for name, stream in zip(packets[::2], packets[1::2]) if name == "datasets"]
        if len(datasets) == 1:
            lines = field_lines(datasets[0].get_object().get_data())
            page = {"index": 0, "markdown": "\n".join(lines)}
            if passages_enabled():
                parts = {name: stream.get_object().get_data() for name, stream in zip(packets[::2], packets[1::2])
                         if name in ("template", "form")}
                if choices := choice_lists(parts.get("template", b""), parts.get("form", b"")):
                    page["xfa_choices"] = choices
            return [page]
    raise ValueError("The PDF has no supported XFA datasets packet.")


# ---------------------------------------------------------------- readable passages (V2_XFA_PASSAGES, task A2)

def passages_enabled():
    """V2_XFA_PASSAGES, off by default: an XFA field line becomes a readable passage with the form's context line."""
    return os.environ.get("V2_XFA_PASSAGES", "").strip().lower() in ("1", "on", "true", "yes")


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def choice_lists(template: bytes, form: bytes) -> dict:
    """{data name: {saved value: shown text}} from the PDF's own packets, else {} (a code is then never expanded).
    The template binds a dropdown field to its data name (`ref="$.InstitutionType"`); the form packet holds the shown
    texts and, in a second `<items save="1">`, the saved values of the same dropdown. A data name whose lists
    disagree between fields drops the disputed codes."""
    try:
        binds = {}
        for field in fromstring(template, forbid_dtd=True).iter():
            if _local(field.tag) == "field" and field.get("name"):
                for bind in field:
                    ref = bind.get("ref") if _local(bind.tag) == "bind" else None
                    if ref and ref.startswith("$."):
                        binds.setdefault(field.get("name"), set()).add(re.sub(r"\[[^\]]*\]", "", ref.split(".")[-1]))
        found = {}
        for field in fromstring(form, forbid_dtd=True).iter():
            items = [i for i in field if _local(i.tag) == "items"] if _local(field.tag) == "field" else []
            names = binds.get(field.get("name"), ())
            if len(items) != 2 or len(names) != 1 or sum(i.get("save") == "1" for i in items) != 1:
                continue
            shown, saved = ([(t.text or "").strip() for t in i] for i in sorted(items, key=lambda i: i.get("save") == "1"))
            if len(shown) == len(saved):
                for code, text in zip(saved, shown):
                    if code and text:
                        found.setdefault(next(iter(names)), {}).setdefault(code, set()).add(text)
        return {n: {c: next(iter(t)) for c, t in codes.items() if len(t) == 1} for n, codes in found.items()}
    except Exception:  # noqa: BLE001 - unreadable packets: no choice lists, so no expansion
        return {}


_DATA = re.compile(r'^xfa:data/(.+?) = (".*")$')
_CHOICE = re.compile(r'^xfa:choice/([^/]+)/(.+?) = (".*")$')
_SEGMENT = re.compile(r"^(\w+)\[(\d+)\]$")
_HEADER = re.compile(r"(Type|RefNum|Id|ID|Number|Version)$")
_KEY = re.compile(r"(Name|Id|ID|Number|RefNum|Date|Type|Amount)$")
LONG_VALUE = 200   # a longer value (a narrative) keeps the old shape and continues over the next passages


def words(name):
    """`LegalName` -> `Legal name`; an acronym keeps its capitals (`DOBRN_Day` -> `DOBRN day`)."""
    parts = re.sub(r"([a-z0-9])([A-Z])|([A-Z])([A-Z][a-z])", r"\1\3 \2\4", name.replace("_", " ")).split()
    parts = [p if p.isupper() and len(p) > 1 else p.lower() for p in parts]
    return " ".join(parts)[:1].upper() + " ".join(parts)[1:]


def _shown(value, name, choices):
    """The value, then its meaning from the form's own choice list, or its words when it is a code (a letter and an
    underscore, like `MBS_CASINO_1`). A number, a signed number, a date or `AB-1234` is never expanded."""
    meaning = choices.get(name, {}).get(value)
    if meaning:
        return f"{value} ({meaning})"
    if "_" in value and re.search(r"[A-Za-z]", value) and re.fullmatch(r"[A-Za-z0-9_.-]+", value):
        return f"{value} ({re.sub(r'[_-]+', ' ', value)})"
    return value


def passage_units(lines, page_choices=None):
    """Units for the lines of an XFA listing: per record one summary unit, then per field one `field` unit of three
    lines (the form's context line, `Group › Label: value`, the original line). A value over LONG_VALUE characters
    stays one text unit with its original line, as today."""
    ok = isinstance(page_choices, dict) and all(isinstance(n, str) and isinstance(c, dict) and all(
        isinstance(a, str) and isinstance(b, str) for a, b in c.items()) for n, c in page_choices.items())
    choices = {n: dict(c) for n, c in (page_choices if ok else {}).items()}   # the page's `xfa_choices`; old pages: choice lines
    for line in lines:
        if m := _CHOICE.match(line):
            choices.setdefault(m[1], {})[m[2]] = json.loads(m[3])
    records = {}
    for line in lines:
        m = _DATA.match(line)
        try:
            segments = [_SEGMENT.match(p) for p in m[1].split("/")] if m else []
            value = json.loads(m[2]) if m else None
        except ValueError:
            segments = []
        if not m or not segments or not all(segments) or not isinstance(value, str):
            if not _CHOICE.match(line):
                records.setdefault(None, []).append((None, None, line))
            continue
        records.setdefault(m[1].split("/")[0], []).append(([(s[1], int(s[2])) for s in segments], value, line))
    units = []
    for root, fields in records.items():
        if root is None:
            units += [{"text": line, "element": "text"} for _, _, line in fields]
            continue
        repeated = {(tuple(segs[:i - 1]), segs[i - 1][0]) for segs, _, _ in fields for i in range(2, len(segs))
                    if segs[i - 1][1] > 1}

        def label(segs):
            groups = [words(name) + (f" {n}" if (tuple(segs[:i]), name) in repeated else "")
                      for i, (name, n) in enumerate(segs[1:-1], 1)]
            return " › ".join([*groups, words(segs[-1][0])])

        def shown(segs, value):
            return f"{label(segs)}: {_shown(value, segs[-1][0], choices)}"
        header = [shown(s, v) for s, v, _ in fields if len(s) == 3 and _HEADER.search(s[-1][0])][:8]
        context = " · ".join([f"Form: {fields[0][0][0][0]}", *header])
        key = [t for s, v, _ in fields if _KEY.search(s[-1][0]) and len(v) <= LONG_VALUE
               and (t := shown(s, v)) not in header][:30]
        units.append({"text": "\n".join([f"Form summary: {context}", *header, *key]), "element": "field"})
        for segs, value, line in fields:
            units.append({"text": "\n".join([context, shown(segs, value), line]), "element": "field"}
                         if len(value) <= LONG_VALUE else {"text": line, "element": "text"})
    return units


def is_readable(text):
    """A passage made by `passage_units`: a field passage (the context line, and an `xfa:data/... = "v"` line) or a
    summary (`Form summary: Form: ...`). A plain chunk that merely starts with `Form: ` is neither."""
    lines = text.split("\n")
    return text.startswith("Form summary: Form: ") or (text.startswith("Form: ") and any(_DATA.match(x.strip()) for x in lines))


def original_line(text):
    """The `xfa:data/... = "value"` line of a readable field passage, else None."""
    return next((x for x in text.split("\n")[::-1] if is_readable(text) and _DATA.match(x.strip())), None)
