"""Mocked browser check of the guard card switch (plan 2026-12-09), at 1440, 980 and 390 px, in English and Traditional
Chinese. Own server on a free port; every /api/admin/* response is a test double. A reader sees no admin page.
Run: `python3 tests_v2/browser_admin_guard.py` (needs V2_PG_BIN and Playwright)."""
import copy
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

from browser_admin import DS, ROOT, check_reader, launch, status
from browser_form_rows import free_port

SHOTS = os.environ.get("CLAUDE_JOB_DIR") and os.path.join(os.environ["CLAUDE_JOB_DIR"], "tmp") or "/private/tmp"
TEXT = {"en": {"on": "On", "off": "Off", "admin": "Set by admin", "default": "Default", "keep": "The code check for configured secrets stays on."},
        "zh-TW": {"on": "開啟", "off": "已關閉", "admin": "管理員設定", "default": "預設", "keep": "針對已設定機密的程式碼檢查一律維持開啟。"}}


def check(base, width, lang, fail=False):
    t, current, posted = TEXT[lang], copy.deepcopy(status(True)), []
    for c in current["guardrails"]["cards"]:
        c.update(state="on", source="default")
    errors = []

    def read(route):
        route.fulfill(json=current)

    def write(route):
        body = json.loads(route.request.post_data)
        posted.append(body)
        if fail:
            return route.fulfill(status=503, json={"error": "Private PostgreSQL access is unavailable"})
        for c in current["guardrails"]["cards"]:
            if c["id"] == body["card"]:
                c.update(state="on" if body["on"] else "off", source="admin", changedBy="admin", changedAt="2026-12-09T06:30:00Z")
        route.fulfill(json=current)
    with sync_playwright() as playwright, launch(playwright) as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/api/admin/status", read)
        page.route("**/api/admin/runs", lambda r: r.fulfill(json={"available": False, "runs": [], "totals": {}}))
        page.route("**/api/admin/guard-cards", write)
        page.goto(base)
        page.evaluate(f"localStorage.setItem('v2.lang', '{lang}')")
        page.goto(base + f"#{DS}/admin-guardrails")
        page.reload()
        expect(page.locator("[data-admin=guardrails]")).to_be_visible(timeout=20000)
        switches = page.locator("[data-switch]")
        assert switches.count() == 7 and all(switches.nth(i).get_attribute("aria-checked") == "true" for i in range(7))
        card = page.locator("[data-card=off_topic]")
        expect(card.locator("[data-source]")).to_have_text(t["default"])
        card.locator("[data-switch]").click()
        if fail:
            expect(card.locator(".ad-error")).to_be_visible()
            assert card.locator("[data-switch]").get_attribute("aria-checked") == "true"       # the old state stays
        else:
            expect(card.locator("[data-switch]")).to_have_attribute("aria-checked", "false")
            expect(card.locator(".ad-switch-text")).to_have_text(t["off"])
            expect(card.locator("[data-source]")).to_contain_text(t["admin"])
            expect(card.locator("[data-source]")).to_contain_text("2026-12-09 06:30:00")
            expect(page.locator("[data-card=prompt_injection] [data-switch]")).to_have_attribute("aria-checked", "true")
        assert posted == [{"card": "off_topic", "on": False}], posted
        expect(page.locator("[data-card=secret_leak]")).to_contain_text(t["keep"])
        assert not page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"), (width, lang)
        if not fail and lang == "en" and width in (1440, 390):
            page.locator("[data-stage=input]").scroll_into_view_if_needed()
            page.screenshot(path=f"{SHOTS}/guard-toggle-{width}.png", full_page=True)
        assert not errors, errors


BANNER = {"en": "Saved admin choices could not be read", "zh-TW": "無法讀取已儲存的管理員選擇"}


def check_unavailable(base, width, lang):
    """Review: `guardrails.choicesUnavailable` shows a banner; without the flag there is none."""
    errors = []
    with sync_playwright() as playwright, launch(playwright) as browser:
        for flagged in (True, False):
            current = copy.deepcopy(status(True))
            current["guardrails"].pop("choicesUnavailable", None)
            if flagged:
                current["guardrails"]["choicesUnavailable"] = True
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/api/admin/status", lambda route: route.fulfill(json=current))
            page.route("**/api/admin/runs", lambda r: r.fulfill(json={"available": False, "runs": [], "totals": {}}))
            page.goto(base)
            page.evaluate(f"localStorage.setItem('v2.lang', '{lang}')")
            page.goto(base + f"#{DS}/admin-guardrails")
            page.reload()
            expect(page.locator("[data-admin=guardrails]")).to_be_visible(timeout=20000)
            banner = page.locator("[data-choices-unavailable]")
            if flagged:
                expect(banner).to_be_visible()
                expect(banner).to_contain_text(BANNER[lang])
                box = banner.bounding_box()
                assert box and box["x"] >= 0 and box["x"] + box["width"] <= width, (width, box)
                if lang == "en" and width in (1440, 390):
                    page.screenshot(path=f"{SHOTS}/guard-unavailable-{width}.png", full_page=True)
            else:
                assert banner.count() == 0
            assert not page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"), (width, lang)
            page.close()
    assert not errors, errors


if __name__ == "__main__":
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-admin-guard-")
    env = {k: v for k, v in os.environ.items() if k not in ("MISTRAL_API_KEY", "V2_TRACE_DIR", "PHOENIX_COLLECTOR_ENDPOINT", "V2_GUARD_MODEL")}
    assert env.get("V2_PG_BIN"), "set V2_PG_BIN to the PostgreSQL bin folder"
    process = subprocess.Popen([str(ROOT / ".venv-v2/bin/python"), "-B", "-m", "semantic_pipeline_v2.workspace_server",
                                "--port", str(port), "--state-dir", state + "/state"], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{port}/"
        for _ in range(60):
            try:
                urllib.request.urlopen(url + "pipeline.js", timeout=2)
                break
            except OSError:
                time.sleep(1)
        for width in (1440, 980, 390):
            for lang in ("en", "zh-TW"):
                check(url, width, lang)
                check(url, width, lang, fail=True)
                check_unavailable(url, width, lang)
        check_reader(url)
        print("Guard switch passed at 1440, 980 and 390 px, in English and Traditional Chinese; failure keeps the old state; an unreadable store shows a banner; a reader sees no admin page.")
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
