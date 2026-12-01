"""Mocked browser check of the original-file pane beside the Evidence reading view (plan 2026-11-28-v2-evidence-original-pane,
cases OP-A1 to OP-A10), at 1440, 980 and 390 px, in English and Simplified Chinese.

Starts its own server on a free port with an empty state and V2_FOUNDATION=1, no provider key. The passages, links, the
original-info answer, the original bytes and the correction route are test doubles. Screenshots go to SHOTS when set.
Run with miniconda python3 (Playwright): `python3 tests_v2/browser_original_pane.py`.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from browser_form_rows import free_port

ROOT = Path(__file__).resolve().parents[1]
SHOTS = os.environ.get("SHOTS")
DS = "manufacturing"
SRC = f"{DS}:source:MFG-101"
NUMBER = f"{DS}:definition:adventureworks_manufacturing_demo/field/Production_Product/ProductNumber"
TEXTS = [   # (kind, text, page, link: None | open | approved | none)
    ("text", "Prose on the first page.", 0, "open"),
    ("field", "合同编号: SC-1", 0, "open"),
    ("field", "买受人: Buyer A", 1, "approved"),
    ("field", "备注: nothing", 1, "none"),
    ("field", "供货方: Seller", 1, "groups"),      # two records of one field in one passage
    ("text", "Prose on the second page.", 1, "none"),
]
CHUNKS = {"chunks": [{"chunk_id": f"c{i}", "source_id": SRC, "order": i, "page": page, "element_kind": kind, "text": text}
                     for i, (kind, text, page, _) in enumerate(TEXTS)]}
ORIGINAL = f"/api/original?dataset={DS}&sourceId={SRC}"


def make_link(i):
    state = TEXTS[i][3]
    if state == "groups":
        return [{**make_link_for("open", i), "record_group": group} for group in ("r1", "r2")]
    return make_link_for(state, i)


def make_link_for(state, i):
    base = {"source_id": SRC, "chunk_id": f"c{i}", "definition_id": NUMBER if state in ("open", "approved") else None,
            "relation": "states_value_of" if state in ("open", "approved") else "none", "stated_value": "x" if state == "open" else None,
            "status": "proposed", "notes": {}, "entity_keys": []}
    if state == "approved":
        base.update(status="corrected", changed=[], actor="admin", recorded_at="2026-11-27T10:30:00")
    return base


def info(kind):
    return {"pdf": {"status": "available", "filename": "contract.pdf", "mimeType": "application/pdf", "bytes": 10, "canPreview": True, "originalUrl": ORIGINAL},
            "audio": {"status": "available", "filename": "call.mp3", "mimeType": "audio/mpeg", "bytes": 10, "canPreview": True, "originalUrl": ORIGINAL},
            "image": {"status": "available", "filename": "scan.png", "mimeType": "image/png", "bytes": 10, "canPreview": True, "originalUrl": ORIGINAL},
            "missing": {"status": "missing"},
            "failed": None}[kind]


def run(base, width, lang="en", kind="pdf", reader=False):
    errors, posts = [], []
    links = [x for i in range(len(TEXTS)) for x in (lambda m: m if isinstance(m, list) else [m])(make_link(i))]
    failed = {"r2": True}
    zh = lang != "en"
    word = (lambda en, cn: cn if zh else en)

    def correction(route):
        body = json.loads(route.request.post_data)
        posts.append(body)
        if body.get("recordGroup") in failed and failed.pop(body["recordGroup"]):    # the first approval of r2 fails
            return route.fulfill(status=503, json={"error": "Private PostgreSQL access is unavailable"})
        found = next(k for k in links if k["chunk_id"] == body["chunkId"] and k["definition_id"] == body["definitionId"]
                     and k.get("record_group") == body.get("recordGroup"))
        found.update(status="corrected", changed=[], actor="admin", recorded_at="2026-11-28T09:00:00")
        route.fulfill(json={"revision": len(posts)})

    def original_info(route):
        if kind == "failed":
            return route.fulfill(status=503, json={"error": "unavailable"})
        route.fulfill(json=info(kind))

    def session(route):
        answer = route.fetch().json()
        answer["principal"]["role"] = "reader"
        route.fulfill(json=answer)

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_init_script(f"try {{ localStorage.setItem('v2.lang', '{lang}'); }} catch (e) {{}}")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/evidence-links/export?*", lambda route: route.fulfill(
            body="".join(json.dumps(k) + "\n" for k in links), content_type="application/x-ndjson"))
        page.route("**/api/chunks?*", lambda route: route.fulfill(json=CHUNKS))
        page.route("**/api/original-info?*", original_info)
        page.route("**/api/original?*", lambda route: route.fulfill(body="original bytes", content_type="text/plain"))
        page.route("**/api/catalog-correction", correction)
        if reader:
            page.route("**/api/session", session)
        page.goto(base + f"#{DS}/evidence/MFG-101")
        page.reload()
        reading = page.get_by_role("button", name=word("Reading", "阅读"))
        expect(reading.first).to_be_visible(timeout=30000)
        reading.first.click()
        expect(page.locator("#chunk-c0")).to_be_visible(timeout=20000)
        pane = page.locator("[data-original-pane]")
        toggle = page.locator("[data-original-toggle]")
        wide = width >= 1100
        tag = f"{width}-{lang}-{kind}" + ("-reader" if reader else "")

        if kind in ("missing", "failed"):    # OP-A3: nothing extra, no error text, passages still shown
            expect(pane).to_have_count(0)
            expect(toggle).to_have_count(0)
            expect(page.locator("#chunk-c0")).to_be_visible()
            assert "unavailable" not in page.locator("main").inner_text()
            assert not errors, errors
            return print(f"No pane ({kind}) passed at {width}px ({lang}).")

        if reader:      # OP-A8 (changed in round 3): a reader gets a pane for text sources only, and still no Approve
            expect(pane).to_have_count(0)
            expect(toggle).to_have_count(0)
            expect(page.get_by_role("link", name="Open original")).to_have_count(0)
            expect(page.locator("[data-approve-one]")).to_have_count(0)
            expect(page.locator("table[data-passage-form] tbody tr")).to_have_count(4)
            assert not errors, errors
            return print(f"Reader gets no PDF pane passed at {width}px ({lang}).")

        if not wide:     # OP-A10: closed behind a button
            expect(pane).to_have_count(0)
            expect(toggle).to_have_text(word("Show original", "显示原件"))
            toggle.click()
        expect(pane).to_be_visible()
        expect(pane).to_contain_text("contract.pdf" if kind == "pdf" else info(kind)["filename"])
        if kind == "audio":
            expect(pane.locator("audio")).to_have_attribute("src", ORIGINAL)
        elif kind == "image":
            assert pane.locator("img").get_attribute("alt"), "image needs a text alternative"
            expect(pane.locator("img")).to_have_attribute("src", ORIGINAL)
        else:
            frame = pane.locator("iframe")
            expect(frame).to_have_attribute("src", ORIGINAL + "#page=1")
            assert frame.get_attribute("title"), "iframe needs a title"
            expect(pane.locator("[data-original-title]")).to_have_text(word("Original · page 1", "原件 · 第 1 页"))
        if wide:    # side by side, the pane sticks
            box_pane, box_list = pane.bounding_box(), page.locator("#chunk-c0").bounding_box()
            assert box_pane["x"] + box_pane["width"] <= box_list["x"] + 1, (box_pane, box_list)
            assert pane.evaluate("e => getComputedStyle(e).position") == "sticky"
        else:
            expect(pane.get_by_role("button", name=word("Hide original", "隐藏原件"))).to_be_visible()
        if kind != "pdf":
            overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
            assert not overflow
            return print(f"Pane ({kind}) passed at {width}px ({lang}).")

        # OP-A6: three columns in the form block, the model field per row
        form = page.locator("table[data-passage-form]")
        rows = form.locator("tbody tr")
        expect(rows).to_have_count(4)
        for row in range(4):
            expect(rows.nth(row).locator("th, td")).to_have_count(3)
        expect(form.locator(".pf-cell-mark")).to_have_count(0)      # no dots in a form list
        expect(page.locator(".pf-group-head").first).to_contain_text(word("3 of 4 linked", "已链接 3 / 4"))
        open_row, approved_row, none_row, groups_row = rows.nth(0), rows.nth(1), rows.nth(2), rows.nth(3)
        expect(open_row.locator("td").nth(1)).to_contain_text(word("Product", "Product"), ignore_case=True)
        expect(approved_row).to_contain_text(word("Approved", "已批准"))
        expect(approved_row.locator("[data-approve-one]")).to_have_count(0)
        expect(none_row).to_contain_text(word("No link", "无链接"))
        if reader:    # OP-A8
            expect(page.locator("[data-approve-one]")).to_have_count(0)
        else:
            expect(open_row.locator("[data-approve-one]")).to_have_count(1)
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/reading-{tag}.png")

        # OP-A2: selecting a row on page 2 moves the pane; a prose passage does too
        frame = pane.locator("iframe")
        approved_row.locator("button[data-cell]").click()
        expect(frame).to_have_attribute("src", ORIGINAL + "#page=2")
        expect(pane.locator("[data-original-title]")).to_have_text(word("Original · page 2", "原件 · 第 2 页"))
        # OP-A9: the detail opens directly under the clicked row, Escape closes it and returns focus to the row
        detail = page.locator("[data-cell-detail]")
        expect(detail).to_have_count(1)
        under = page.evaluate("""() => { const d = document.querySelector('[data-cell-detail]');
          const row = d.closest('tr'); const prev = row.previousElementSibling;
          return !!prev && !!prev.querySelector('button[aria-pressed="true"]') && !!prev.closest('[data-passage-form]'); }""")
        assert under, "the detail is not directly under the clicked row"
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/detail-{tag}.png")
        page.keyboard.press("Escape")
        expect(detail).to_have_count(0)
        expect(approved_row.locator("button[data-cell]")).to_be_focused()
        page.locator("#chunk-c0 .pf-passage").click()
        expect(frame).to_have_attribute("src", ORIGINAL + "#page=1")
        page.locator("#chunk-c5 .pf-passage").click()
        expect(frame).to_have_attribute("src", ORIGINAL + "#page=2")

        # Review 1 and 2: no context change on focus, no unnamed tab stop, a real button names the page
        assert page.locator(".pf-passage[tabindex]").count() == 0
        frame = pane.locator("iframe")
        page.locator("#chunk-c0 button").first.focus()
        page.wait_for_timeout(200)
        expect(frame).to_have_attribute("src", ORIGINAL + "#page=2")
        page.locator("#chunk-c0").get_by_role("button", name=word("Show page 1", "显示第 1 页")).click()
        expect(frame).to_have_attribute("src", ORIGINAL + "#page=1")
        page.get_by_role("button", name=word("Show page 2", "显示第 2 页")).first.press("Enter")
        expect(frame).to_have_attribute("src", ORIGINAL + "#page=2")

        # OP-A7: Approve in a row writes one correction and the row shows Approved
        if not reader:
            open_row.locator("[data-approve-one]").click()
            expect(open_row).to_contain_text(word("Approved", "已批准"))
            expect(open_row.locator("[data-approve-one]")).to_have_count(0)
            assert posts == [{"dataset": DS, "kind": "evidence_link", "chunkId": "c1", "definitionId": NUMBER,
                              "patch": {"status": "corrected"}}], posts
            # Review 3: two record groups of one field; each has its own state, its own error and its own POST
            buttons = groups_row.locator("[data-approve-one]")
            expect(buttons).to_have_count(2)
            buttons.nth(1).click()      # r2 fails first: the error shows under r2 only, r1 keeps its button
            expect(groups_row.locator(".pf-error")).to_have_count(1)
            expect(groups_row.locator("li").nth(0).locator(".pf-error")).to_have_count(0)
            expect(buttons).to_have_count(2)
            buttons.nth(0).click()      # r1 is approved: r2 still has its own Approve
            expect(groups_row.locator("li").nth(0)).to_contain_text(word("Approved", "已批准"))
            expect(groups_row.locator("[data-approve-one]")).to_have_count(1)
            expect(groups_row.locator("li").nth(1)).not_to_contain_text(word("Approved", "已批准"))
            assert [p.get("recordGroup") for p in posts[1:]] == ["r2", "r1"], posts
            assert all(p["patch"] == {"status": "corrected"} and p["chunkId"] == "c4" for p in posts[1:]), posts

        # OP-A10: hide, and no horizontal page scroll
        pane.get_by_role("button", name=word("Hide original", "隐藏原件")).click()
        expect(pane).to_have_count(0)
        expect(toggle).to_have_text(word("Show original", "显示原件"))
        toggle.click()
        expect(pane).to_be_visible()
        overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow, f"horizontal page scroll at {width}px"
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/after-{tag}.png")
        assert not errors, errors
        print(f"Original pane passed at {width}px ({lang}).")


# ---- Round 2: XFA note, text source, XFA labels, long forms (OP-B1 to OP-B6) ----
TEXT = ("Intro line.\n\nThe buyer pays <b>net 30</b> days.\n\nSecond clause text.\n\nLast bit.\n\n"
        "## 1. Parties\nThe buyer, A Ltd.\nThe seller, B Ltd.\n\nNext clause.\n\nNRIC S•••••••D noted here.")
RAW = "RAW ORIGINAL: the pane must not show this file's bytes"
HEADING = "1. Parties\nThe buyer, A Ltd.\nThe seller, B Ltd."
XFA_PASSAGES = ['xfa: data/STR[1]/Header[1]/FormType[1] = "STR"', 'xfa: data/STR[1]/Account[2]/Number[1] = "A-9"',
                'xfa: data/STR[1]/Header[1]/Note[1] = "no \\"quote\\" here"']


def scenario(name):
    """(chunks, links, info answer, original body, source status)"""
    def chunk(i, kind, text, **more):
        return {"chunk_id": f"c{i}", "source_id": SRC, "order": i, "page": 0, "element_kind": kind, "text": text, **more}

    def link(i, linked=False):
        return {"source_id": SRC, "chunk_id": f"c{i}", "definition_id": NUMBER if linked else None,
                "relation": "states_value_of" if linked else "none", "stated_value": "x" if linked else None,
                "status": "proposed", "notes": {}, "entity_keys": []}
    if name == "xfa":
        chunks = [chunk(i, "field", text) for i, text in enumerate(XFA_PASSAGES)]
        return chunks, [link(i, i == 0) for i in range(len(chunks))], info("pdf"), "x", "xfa_render_required"
    if name in ("text", "longtext"):
        body = TEXT if name == "text" else "Opening paragraph.\n\n" + "word " * 50000      # served by /api/original-text
        a = TEXT.index("The buyer")
        chunks = [chunk(0, "text", "Intro line.", start_offset=0, end_offset=11, page=0),
                  chunk(1, "text", "The buyer pays <b>net 30</b> days.", start_offset=a, end_offset=a + len("The buyer pays <b>net 30</b> days."), page=0),
                  chunk(2, "text", "Second clause text.\nmore not in file", start_offset=0, end_offset=5, page=0),   # offsets off: first line
                  chunk(3, "text", "Not in the file anywhere", start_offset=900, end_offset=920, page=0),
                  chunk(4, "text", HEADING, start_offset=0, end_offset=len(HEADING), page=0),     # "## " dropped, offsets off: the whole passage is marked
                  chunk(5, "text", "Next clause.", page="None"),
                  chunk(6, "text", "NRIC S•••••••D noted here.", start_offset=3, end_offset=9, page=0)]    # masked like the pane text
        answer = {**info("pdf"), "filename": "terms.md", "mimeType": "text/plain"}
        return chunks, [link(i) for i in range(7)], answer, body, None
    rows, linked = (14, (2, 7, 11)) if name == "long" else (4, (1,)) if name == "short" else (14, ())
    chunks = [chunk(i, "field", f"字段{i}: 值{i}") for i in range(rows)]
    return chunks, [link(i, i in linked) for i in range(rows)], info("pdf"), "x", None


def mark_status(node, status):
    if isinstance(node, dict):
        if node.get("id") == SRC:
            node["status"] = status
        for value in node.values():
            mark_status(value, status)
    elif isinstance(node, list):
        for value in node:
            mark_status(value, status)


def run2(base, width, lang, name, hash_tail="", shots=True):
    errors = []
    chunks, links, answer, body, status = scenario(name)
    zh = lang != "en"
    word = (lambda en, cn: cn if zh else en)

    def workspace(route):
        data = route.fetch().json()
        mark_status(data, status)
        route.fulfill(json=data)

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_init_script(f"try {{ localStorage.setItem('v2.lang', '{lang}'); }} catch (e) {{}}")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/evidence-links/export?*", lambda route: route.fulfill(
            body="".join(json.dumps(k) + "\n" for k in links), content_type="application/x-ndjson"))
        page.route("**/api/chunks?*", lambda route: route.fulfill(json={"chunks": chunks}))
        page.route("**/api/original-info?*", lambda route: route.fulfill(json=answer))
        # the pane takes the text from the masked route, never from the file's own bytes
        page.route("**/api/original?*", lambda route: route.fulfill(body=RAW, content_type="text/plain; charset=utf-8"))
        page.route("**/api/original-text?*", lambda route: route.fulfill(json={"text": body[:200000], "truncated": len(body) > 200000}))
        if status:
            page.route("**/api/workspace", workspace)
        page.goto(base + f"#{DS}/evidence/MFG-101{hash_tail}")
        page.reload()
        reading = page.get_by_role("button", name=word("Reading", "阅读"))
        expect(reading.first).to_be_visible(timeout=30000)
        if not hash_tail:
            reading.first.click()
        expect(page.locator("#chunk-c0, [data-passage-form], [data-cell]").first).to_be_visible(timeout=20000)
        pane, toggle = page.locator("[data-original-pane]"), page.locator("[data-original-toggle]")
        if width < 1100 and name in ("xfa", "text", "longtext"):
            toggle.click()
        tag = f"{name}-{width}-{lang}"

        if name == "xfa":      # OP-B1 and OP-B4
            expect(pane).to_be_visible()
            expect(pane.locator("iframe, embed, object")).to_have_count(0)
            note = pane.locator("[data-xfa-note]")
            expect(note).to_contain_text(word("A browser cannot display this Adobe form.", "浏览器无法显示这份 Adobe 表单。"))
            expect(note).to_contain_text(word("read from the form's own data", "表单自身的数据"))
            expect(pane.get_by_role("link", name=word("Open original", "打开原件"))).to_have_attribute("href", ORIGINAL)
            assert pane.bounding_box()["height"] < 420, "the note pane is as tall as its note"
            assert note.bounding_box()["width"] >= pane.bounding_box()["width"] - 4
            labels = page.locator("table[data-passage-form] tbody th")
            expect(labels.nth(0)).to_have_text("Header › FormType")
            expect(labels.nth(1)).to_have_text("Account[2] › Number")
            assert labels.nth(0).get_attribute("title") == "data/STR[1]/Header[1]/FormType[1]"
            values = page.locator("table[data-passage-form] tbody tr td:nth-child(2)")
            expect(values.nth(0)).to_have_text("STR")
            expect(values.nth(1)).to_have_text("A-9")
            expect(values.nth(2)).to_have_text('no "quote" here')
        elif name in ("text", "longtext"):
            expect(pane).to_be_visible()
            text = pane.locator("[data-original-text]")
            expect(text).to_be_visible()
            assert pane.locator("iframe").count() == 0
            assert abs(text.bounding_box()["width"] - pane.locator(".pf-original-body").bounding_box()["width"]) < 2, "the text fills the pane"
            if name == "longtext":
                expect(pane.locator("[data-original-cut]")).to_contain_text(word("first 200,000 characters", "前 200,000 个字符"))
                assert len(text.inner_text()) < 200100
                assert RAW not in text.inner_text()
            else:
                expect(text).to_contain_text("<b>net 30</b>")
                assert "<b>net 30</b>" in text.inner_text() and text.locator("b").count() == 0     # text, never HTML
                body_font = page.evaluate("getComputedStyle(document.body).fontFamily")
                assert text.evaluate("e => getComputedStyle(e).fontFamily") == body_font
                assert text.evaluate("e => getComputedStyle(e).whiteSpace") == "pre-wrap"
                expect(text.locator("mark")).to_have_count(0)
                page.locator("#chunk-c1 .pf-passage").click()                 # offsets match
                expect(text.locator("mark")).to_have_text("The buyer pays <b>net 30</b> days.")
                if SHOTS and shots:
                    page.wait_for_timeout(500)
                    page.screenshot(path=f"{SHOTS}/text-marked-{width}-{lang}.png")
                page.locator("#chunk-c2 .pf-passage").click()                 # offsets off: its first line is found
                expect(text.locator("mark")).to_have_text("Second clause text.")
                page.locator("#chunk-c3 .pf-passage").click()                 # not found: nothing marked, nothing breaks
                expect(text.locator("mark")).to_have_count(0)
                expect(text).to_be_visible()
                # a heading passage of several lines, "## " dropped from its text: the whole passage is marked
                page.locator("#chunk-c4 .pf-passage").click()
                expect(text.locator("mark")).to_have_text(HEADING)
                # a real button on every passage, whatever its page; no "Show page" for a text file
                expect(page.get_by_role("button", name=word("Show page 1", "显示第 1 页"))).to_have_count(0)
                buttons = page.get_by_role("button", name=word("Show in original", "在原件中显示"))
                expect(buttons).to_have_count(7)
                expect(page.locator("#chunk-c0 .pf-locator")).not_to_contain_text(word("page 1", "第 1 页"))   # a text file has no pages
                buttons.nth(5).press("Enter")                                  # page 'None'
                expect(text.locator("mark")).to_have_text("Next clause.")
                buttons.nth(6).press("Enter")                                  # OP-C7: the masked passage is marked whole
                expect(text.locator("mark")).to_have_text("NRIC S•••••••D noted here.")
                assert RAW not in text.inner_text()
                buttons.nth(1).focus()
                buttons.nth(1).press("Enter")                                  # keyboard only
                expect(text.locator("mark")).to_have_text("The buyer pays <b>net 30</b> days.")
        else:                   # OP-B5 and OP-B6
            form = page.locator("table[data-passage-form]")
            rows = form.locator("tbody tr")
            more = page.locator("[data-show-fields]")
            if name == "long":
                expect(rows).to_have_count(3)
                expect(more).to_have_text(word("Show all 14 fields", "显示全部 14 个字段"))
                expect(page.locator(".pf-group-head")).to_contain_text(word("3 of 14 linked", "已链接 3 / 14"))
                if SHOTS and shots:
                    page.screenshot(path=f"{SHOTS}/longform-closed-{tag}.png")
                more.click()
                expect(rows).to_have_count(14)
                expect(more).to_have_text(word("Show linked fields only", "仅显示已链接字段"))
                expect(page.locator(".pf-group-head")).to_contain_text(word("3 of 14 linked", "已链接 3 / 14"))
                if SHOTS and shots:
                    page.screenshot(path=f"{SHOTS}/longform-open-{tag}.png")
                more.click()
                expect(rows).to_have_count(3)
                # OP-B6: the "No link" chip needs the unlinked rows
                page.get_by_role("button", name=word("No link", "无链接")).filter(has_text="11").first.click()
                expect(rows).to_have_count(14)      # the unlinked rows join the linked ones
            else:
                expect(rows).to_have_count(4 if name == "short" else 14)
                expect(more).to_have_count(0)
        overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow, f"horizontal page scroll at {width}px"
        if SHOTS and shots and name in ("xfa", "text"):
            page.screenshot(path=f"{SHOTS}/{tag}.png")
        assert not errors, errors
        print(f"Round 2 {name} passed at {width}px ({lang}).")


def run_reader(base, kind):
    """OP-C6: a reader gets a text pane (masked text from the new route); no pane, no Open original for PDF, audio, XFA."""
    chunks, links, answer, body, status = scenario("text" if kind == "text" else "short")
    if kind == "audio":
        answer = info("audio")
    if kind == "xfa":
        status = "xfa_render_required"
    asked = []

    def session(route):
        data = route.fetch().json()
        data["principal"]["role"] = "reader"
        route.fulfill(json=data)

    def workspace(route):
        data = route.fetch().json()
        mark_status(data, status)
        route.fulfill(json=data)

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.route("**/api/evidence-links/export?*", lambda route: route.fulfill(
            body="".join(json.dumps(k) + "\n" for k in links), content_type="application/x-ndjson"))
        page.route("**/api/chunks?*", lambda route: route.fulfill(json={"chunks": chunks}))
        page.route("**/api/original-info?*", lambda route: route.fulfill(json=answer))
        page.route("**/api/original?*", lambda route: asked.append(route.request.url) or route.fulfill(body=RAW, content_type="text/plain"))
        page.route("**/api/original-text?*", lambda route: route.fulfill(json={"text": body, "truncated": False}))
        page.route("**/api/session", session)
        if status:
            page.route("**/api/workspace", workspace)
        page.goto(base + f"#{DS}/evidence/MFG-101")
        page.reload()
        page.get_by_role("button", name="Reading").first.click()
        expect(page.locator("[data-cell], #chunk-c0").first).to_be_visible(timeout=30000)
        if kind == "text":
            expect(page.locator("[data-original-text]")).to_contain_text("The buyer pays")
            assert RAW not in page.locator("[data-original-pane]").inner_text()
        else:
            expect(page.locator("[data-original-pane]")).to_have_count(0)
            expect(page.locator("[data-original-toggle]")).to_have_count(0)
            expect(page.get_by_role("link", name="Open original")).to_have_count(0)
        assert not asked, "a reader page never fetches the raw original"
        print(f"Round 3 reader ({kind}) passed.")


def run_observation(base):
    """OP-B6: a passage link to an unlinked row of a long form shows that row."""
    chunks, links, answer, body, status = scenario("long")
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        page.route("**/api/evidence-links/export?*", lambda route: route.fulfill(
            body="".join(json.dumps(k) + "\n" for k in links), content_type="application/x-ndjson"))
        page.route("**/api/chunks?*", lambda route: route.fulfill(json={"chunks": chunks}))
        page.route("**/api/original-info?*", lambda route: route.fulfill(json=answer))
        page.route("**/api/original?*", lambda route: route.fulfill(body=body, content_type="text/plain"))
        page.goto(base + f"#{DS}/evidence/MFG-101/c5")
        page.reload()
        rows = page.locator("table[data-passage-form] tbody tr")
        expect(page.locator("[data-cell-detail]")).to_be_visible(timeout=30000)
        expect(rows.filter(has_text="值5").first).to_be_visible()
        expect(page.locator("[data-show-fields]")).to_have_text("Show all 14 fields")
        print("Round 2 passage link into a long form passed.")


if __name__ == "__main__":
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-original-pane-")
    env = {k: v for k, v in os.environ.items() if k not in ("MISTRAL_API_KEY",)}
    assert env.get("V2_PG_BIN"), "set V2_PG_BIN to the PostgreSQL bin folder"
    env["V2_FOUNDATION"] = "1"
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
    process = subprocess.Popen([str(ROOT / ".venv-v2/bin/python"), "-B", "-m", "semantic_pipeline_v2.workspace_server",
                                "--port", str(port), "--state-dir", state + "/state"],
                               cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{port}/"
        for _ in range(60):
            try:
                urllib.request.urlopen(url + "pipeline.js", timeout=2)
                break
            except OSError:
                time.sleep(1)
        for width in (1440, 980, 390):
            run(url, width)
            run(url, width, "zh-CN")
        run(url, 1440, kind="audio")
        run(url, 1440, kind="image")
        run(url, 1440, kind="missing")
        run(url, 1440, kind="failed")
        run(url, 1440, reader=True)
        for width in (1440, 390):
            for lang in ("en", "zh-CN"):
                for name in ("xfa", "text", "long"):
                    run2(url, width, lang, name)
        run2(url, 1440, "en", "longtext")
        run2(url, 1440, "en", "short")
        run2(url, 1440, "en", "nolink")
        run_observation(url)
        for kind in ("text", "pdf", "audio", "xfa"):
            run_reader(url, kind)
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
