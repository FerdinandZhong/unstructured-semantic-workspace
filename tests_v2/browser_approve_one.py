"""Mocked browser check of the one-link Approve button on the Evidence page (prose cards and the table-cell passage
panel), at 1440, 980 and 390 px in English and once at 980 px in Simplified Chinese.

Starts its own server on a free port with an empty state and V2_FOUNDATION=1, no provider key. The passages, links and
the single correction route are test doubles: a POST to /api/catalog-correction marks the named link approved in the
mocked export, so a reload shows the stored state. Screenshots of one card before and after go to SHOTS when set.
Run with miniconda python3 (Playwright): `python3 tests_v2/browser_approve_one.py`.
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
TEXTS = [   # (kind, text, link status or None for no link)
    ("text", "Prose A names product number BK-9.", "proposed"),
    ("text", "Prose B, flagged by the second check.", "flagged"),
    ("text", "Prose C, already approved.", "approved"),
    ("text", "Prose D, removed.", "rejected"),
    ("text", "Prose E has no link.", None),
    ("text", "Prose F, degraded.", "degraded"),
    ("text", "Prose G, not processed.", "not_processed"),
    ("text", "## 一、标的物 · 第1行: Alpha | BK-1", None),
    ("field", "名称: Alpha", None), ("field", "规格型号: BK-1", "proposed"),
    ("text", "## 一、标的物 · 第2行: Beta | FR-2", None),
    ("field", "名称: Beta", None), ("field", "规格型号: FR-2", "proposed"),
]
CHUNKS = {"chunks": [{"chunk_id": f"c{i}", "source_id": SRC, "order": i, "page": 0, "element_kind": kind, "text": text}
                     for i, (kind, text, _) in enumerate(TEXTS)]}


def make_link(i):
    status = TEXTS[i][2]
    base = {"source_id": SRC, "chunk_id": f"c{i}", "definition_id": NUMBER if status else None,
            "relation": "states_value_of" if status else "none", "stated_value": TEXTS[i][1].split(" ")[-1].rstrip(".") if status else None,
            "status": status or "proposed", "notes": {}, "entity_keys": []}
    if status == "flagged":
        base.update(status="proposed", notes={"flag": [{"rule": "verify", "detail": "the value is not stated"}]})
    if status == "approved":
        base.update(status="corrected", changed=[], actor="admin", recorded_at="2026-11-26T09:15:00")
    return base


def run(base, width, lang="en"):
    errors, posts, held = [], [], []
    links = [make_link(i) for i in range(len(TEXTS))]
    mode = {"fail": True, "hold": False}

    def correction(route):
        body = json.loads(route.request.post_data)
        posts.append(body)
        if mode["fail"]:          # the first approval fails: the error shows and the button works again
            mode["fail"] = False
            return route.fulfill(status=503, json={"error": "Private PostgreSQL access is unavailable"})
        found = next(k for k in links if k["chunk_id"] == body["chunkId"] and k["definition_id"] == body["definitionId"])
        found.update(status="corrected", changed=[], actor="admin", recorded_at="2026-11-27T10:30:00")
        if mode["hold"]:
            held.append(route)
            return None
        return route.fulfill(json={"revision": len(posts)})

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_init_script(f"try {{ localStorage.setItem('v2.lang', '{lang}'); }} catch (e) {{}}")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/evidence-links/export?*", lambda route: route.fulfill(
            body="".join(json.dumps(k) + "\n" for k in links), content_type="application/x-ndjson"))
        page.route("**/api/chunks?*", lambda route: route.fulfill(json=CHUNKS))
        page.route("**/api/catalog-correction", correction)
        zh = lang != "en"
        word = (lambda en, cn: cn if zh else en)
        approve_name, all_word = word("Approve", "批准"), word("Approve all links", "批准全部链接")

        def open_reading():
            reading = page.get_by_role("button", name=word("Reading", "阅读"))
            expect(reading.first).to_be_visible(timeout=30000)
            reading.first.click()
            expect(page.locator("#chunk-c0 [data-link]")).to_have_count(1, timeout=20000)

        page.goto(base + f"#{DS}/evidence/MFG-101")
        page.reload()
        open_reading()
        approve_all = page.locator("[data-approve-all]")
        # Approve all counts c0, c1, c5 and c6 (degraded and not processed, named field), and the two table cells: unchanged by this feature
        expect(approve_all).to_have_text(f"{all_word} · 6")

        card = page.locator("#chunk-c0 [data-link]")
        button = card.locator("[data-approve-one]")
        expect(button).to_have_count(1)
        expect(button).to_have_text(approve_name)
        # Approve comes first among the card's actions
        assert card.locator(".pf-actions button").first.get_attribute("data-approve-one") is not None
        # a flagged link can be approved; its flag stays until then
        flagged = page.locator("#chunk-c1 [data-link]")
        expect(flagged.locator("[data-approve-one]")).to_have_count(1)
        expect(flagged).to_contain_text(word("Needs a closer look", "需要再看一眼"))
        # reviewed, removed, no-link, degraded and not-processed links have no Approve button
        for chunk in ("c2", "c3", "c4", "c5", "c6"):
            expect(page.locator(f"#chunk-{chunk} [data-approve-one]")).to_have_count(0)

        if SHOTS:
            card.screenshot(path=f"{SHOTS}/card-before-{width}-{lang}.png")
            if width == 980 and not zh:      # many cards at once: Approve must not shout
                page.locator("#chunk-c0").scroll_into_view_if_needed()
                page.screenshot(path=f"{SHOTS}/page-before-{width}-{lang}.png")

        # keyboard: Shift+Tab from Edit reaches Approve, with a visible focus ring
        card.get_by_role("button", name=word("Edit", "编辑")).focus()
        page.keyboard.press("Shift+Tab")
        expect(button).to_be_focused()
        ring = button.evaluate("e => getComputedStyle(e).outlineStyle + ' ' + getComputedStyle(e).outlineWidth")
        assert not ring.startswith("none") and not ring.endswith(" 0px"), ring

        # failure: the card shows the error in the error style, and the button works again
        page.keyboard.press("Enter")
        expect(card.locator(".pf-error")).to_be_visible()
        if not zh:
            expect(card.locator(".pf-error")).to_contain_text("Private PostgreSQL access is unavailable")
        expect(button).to_be_enabled()
        if SHOTS and width == 1440 and not zh:
            card.screenshot(path=f"{SHOTS}/card-error-{width}-{lang}.png")

        # while the request runs the button is disabled
        mode["hold"] = True
        button.click()
        expect(button).to_be_disabled()
        expect(button).to_have_text(word("Approving…", "正在批准……"))
        page.wait_for_timeout(100)
        held[0].fulfill(json={"revision": len(posts)})
        mode["hold"] = False
        assert posts[-1] == {"dataset": DS, "kind": "evidence_link", "chunkId": "c0", "definitionId": NUMBER,
                             "patch": {"status": "corrected"}}, posts[-1]

        # after approval: the Approved tag and stamp, no Approve button, Approve all one fewer
        expect(card.locator(".pf-link-head")).to_contain_text(word("Approved", "已批准"))
        expect(card).to_contain_text("admin")
        expect(card).to_contain_text("2026-11-27 10:30")
        expect(button).to_have_count(0)
        # focus does not fall to the page: it moves to the card's next action
        expect(card.get_by_role("button", name=word("Edit", "编辑"))).to_be_focused()
        expect(card.locator(".pf-error")).to_have_count(0)
        expect(approve_all).to_have_text(f"{all_word} · 5")
        if SHOTS:
            card.screenshot(path=f"{SHOTS}/card-after-{width}-{lang}.png")
        overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow, f"horizontal page scroll on Evidence at {width}px"

        # the passage panel of a table cell uses the same card
        cell = page.locator("table[data-passage-table] button[data-cell]").filter(has_text="BK-1")
        cell.click()
        detail = page.locator("[data-cell-detail] [data-link]")
        expect(detail).to_have_count(1)
        detail.locator("[data-approve-one]").click()
        expect(detail.locator(".pf-link-head")).to_contain_text(word("Approved", "已批准"))
        expect(detail.locator("[data-approve-one]")).to_have_count(0)
        expect(approve_all).to_have_text(f"{all_word} · 4")

        # the state survives a reload
        page.reload()
        open_reading()
        expect(page.locator("#chunk-c0 [data-link] .pf-link-head")).to_contain_text(word("Approved", "已批准"))
        expect(page.locator("#chunk-c0 [data-approve-one]")).to_have_count(0)
        expect(page.locator("[data-approve-all]")).to_have_text(f"{all_word} · 4")
        assert len(posts) == 3, posts
        assert not errors, errors
        print(f"Approve one link passed at {width}px ({lang}).")


if __name__ == "__main__":
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-approve-one-")
    env = {k: v for k, v in os.environ.items() if k not in ("MISTRAL_API_KEY",)}
    assert env.get("V2_PG_BIN"), "set V2_PG_BIN to the PostgreSQL bin folder"
    env["V2_FOUNDATION"] = "1"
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
        run(url, 980, "zh-CN")
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
