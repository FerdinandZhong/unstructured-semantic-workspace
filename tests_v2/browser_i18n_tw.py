"""T-11 (plan 2026-12-08-v2-zh-tw-ui): the workspace in Traditional Chinese (Taiwan), at 1440, 980 and 390 px.

Part 1, offline preview (file://): the shell pages. The language switch offers English, 简体中文 and 繁體中文. A sample of
visible texts equals values of the zh-TW dictionaries, no English run is left (the rules of browser_i18n_shell.py), and
no character of tests_v2/fixtures/zh_tw/simplified_only.txt is visible outside the data.
Part 2, a local server with every admin and Ask call a test double (the setup of browser_admin.py): the Administration
pages and the Ask guardrail chips show the dictionary values.
Every page: no horizontal overflow, no console error. Screenshots go to a temp folder, or to V2_SHOTS.
It needs the three zh-TW dictionary files and the fixture: a missing file stops the run with a clear message.
Run with the Python that has Playwright: `V2_PG_BIN=... python3 tests_v2/browser_i18n_tw.py`.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import browser_admin as AD
import browser_i18n_shell as SH
from browser_form_rows import free_port

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "docs/design/v2-workspace"
SHOTS = Path(os.environ.get("V2_SHOTS") or Path(tempfile.gettempdir()) / "v2-tw-shots")
WIDTHS = (1440, 980, 390)
AREAS = ("pipeline", "server", "shell")
SIMPLIFIED = ROOT / "tests_v2/fixtures/zh_tw/simplified_only.txt"


def dictionary(area):
    path = WEB / f"i18n/zh-TW.{area}.js"
    if not path.is_file():
        sys.exit(f"missing {path.relative_to(ROOT)}: the zh-TW dictionaries are required for this check")
    text = path.read_text(encoding="utf-8")
    return json.loads(text[text.index("{", text.index("register(")):text.rindex("}") + 1])


if not SIMPLIFIED.is_file():
    sys.exit(f"missing {SIMPLIFIED.relative_to(ROOT)}")
TW = {area: dictionary(area) for area in AREAS}
SIMPLE = "".join(SIMPLIFIED.read_text(encoding="utf-8").split())


def tw(key, **vars):
    """The zh-TW text of an English key, as the page shows it (the React pages store `{name}` as full-width braces)."""
    wide = re.sub(r"\{(\w+)\}", r"｛\1｝", key)
    for area in ("pipeline", "shell", "server"):
        text = TW[area].get(wide) or TW[area].get(key)
        if text:
            return re.sub(r"[{｛](\w+)[}｝]", lambda m: str(vars.get(m.group(1), m.group(0))), text)
    raise KeyError(key)


# the visible text that is not data, with every character of the simplified-only list (the data strings are taken out)
LEAKS = """([chars]) => {
  const data = [];
  const walk = value => { if (typeof value === 'string') { if (value.length > 2) data.push(value); }
    else if (value && typeof value === 'object') Object.values(value).forEach(walk); };
  try { walk(workspaceDatasets); } catch {}
  walk(window.V2_WORKSPACE_DATA);
  data.sort((a, b) => b.length - a.length);
  const found = [], nodes = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (nodes.nextNode()) {
    const el = nodes.currentNode.parentElement;
    if (!el || el.closest('script,style,svg,textarea,[hidden],[data-lang-switch]')) continue;
    let text = nodes.currentNode.nodeValue;
    for (const item of data) if (text.includes(item)) text = text.split(item).join(' ');
    const hit = [...text].filter(c => chars.includes(c));
    if (hit.length) found.push(text.trim().slice(0, 80) + ' -> ' + hit.join(''));
  }
  return found;
}"""
OVERFLOW = "document.documentElement.scrollWidth > document.documentElement.clientWidth"


def shell(width):
    """Part 1: the shell pages from the file, in zh-TW."""
    errors, shown, leaks, english = [], set(), {}, {}
    values = [v for v in TW["shell"].values() if 2 <= len(v) <= 30 and "{" not in v]
    with sync_playwright() as playwright, AD.launch(playwright) as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.add_init_script("localStorage.setItem('v2.lang', 'zh-TW')")
        page.on("pageerror", lambda error: errors.append(str(error)))     # no console listener: file:// has no /api, as in browser_i18n_shell.py
        page.goto(SH.BASE + "#datasets")
        sources = page.evaluate("Object.fromEntries(Object.entries(workspaceDatasets).map(([id, d]) => [id, d.sources.slice(0, 2).map(s => s.id)]))")
        pages = list(SH.PAGES) + [f"#{ds}/ingest/{sid}" for ds, ids in sources.items() for sid in ids]
        for fragment in pages:
            page.goto(SH.BASE + fragment)
            page.reload()
            page.wait_for_function("document.querySelector('#workspace-main')?.children.length > 0")
            page.wait_for_timeout(200)
            assert page.evaluate("document.documentElement.lang") == "zh-TW"
            text = page.evaluate("document.body.innerText")
            shown |= {v for v in values if v in text}
            bad = page.evaluate(SH.COLLECT, [SH.ALLOW])
            if bad:
                english[fragment] = bad
            bad = page.evaluate(LEAKS, [SIMPLE])
            if bad:
                leaks[fragment] = bad
            assert not page.evaluate(OVERFLOW), (fragment, width)
        page.goto(SH.BASE + "#datasets")
        page.reload()
        switch = page.locator("[data-lang-switch] button")
        assert switch.all_text_contents() == ["English", "简体中文", "繁體中文"], switch.all_text_contents()
        assert switch.nth(2).get_attribute("aria-pressed") == "true" and switch.nth(0).get_attribute("aria-pressed") == "false"
        assert not page.evaluate(OVERFLOW), ("language switch", width)
        page.screenshot(path=str(SHOTS / f"shell-{width}.png"), full_page=True)
    assert len(shown) >= 25, f"only {len(shown)} dictionary values were seen on the shell pages"
    assert not english, english
    assert not leaks, leaks
    assert not errors, errors
    return len(pages), len(shown)


def server_pages(base, width):
    """Part 2: the Administration pages and the Ask chips, in zh-TW."""
    errors, tested = [], []
    with sync_playwright() as playwright, AD.launch(playwright) as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.route("**/api/admin/status", lambda r: r.fulfill(json=AD.status(True)))
        page.route("**/api/admin/runs", lambda r: r.fulfill(json=AD.RUNS))
        page.route("**/api/admin/models/test", lambda r: (tested.append(1), r.fulfill(json={"role": "chat", "ok": True, "detail": "OK"}))[1])

        def ask(route):
            body = json.loads(route.request.post_data)
            route.fulfill(json=AD.answer(body["text"], AD.CHIPS[body["text"]][0], AD.CHIPS[body["text"]][1]))
        page.route("**/api/ask", ask)
        page.route("**/api/answer/detail", lambda r: r.fulfill(json={"suggestions": []} if json.loads(r.request.post_data)["mode"] == "next" else {"kind": None}))
        page.goto(base)
        page.evaluate("localStorage.setItem('v2.lang', 'zh-TW')")

        def open_page(name):
            page.goto(base + f"#{AD.DS}/admin-{name}")
            page.reload()
            expect(page.locator(f"[data-admin={name}]")).to_be_visible(timeout=20000)
            bad = page.evaluate(LEAKS, [SIMPLE])
            assert not bad, (name, bad)
            assert not page.evaluate(OVERFLOW), (name, width)
            page.screenshot(path=str(SHOTS / f"admin-{name}-{width}.png"), full_page=True)
            return page.locator("#pf-root")

        host = open_page("tracing")
        assert page.locator("#rail .nav-group", has_text=tw("Administration")).count() == 1
        expect(host.get_by_role("heading", name=tw("Agent run tracing"))).to_be_visible()
        expect(host.get_by_text(tw("Collecting"), exact=True)).to_be_visible()
        host = open_page("guardrails")
        expect(host.locator("[data-stage=input] [data-card]")).to_have_count(5)
        host = open_page("models")
        expect(host.locator("[data-role]")).to_have_count(4)
        host.locator("[data-role=chat] button").click()
        assert tested

        page.goto(base + f"#{AD.DS}/ask")
        page.reload()
        for text, (_, trace, chips) in AD.CHIPS.items():
            page.get_by_label(tw("Question")).fill(text)
            page.get_by_role("button", name=tw("Ask"), exact=True).click()
            card = page.locator("[data-answer]").last
            expect(card.locator("h2")).to_have_text(text, timeout=20000)
            found = card.locator("[data-guard-chip]")
            expect(found).to_have_count(len(chips))
            for i, (_, en, _) in enumerate(chips):
                shown = found.nth(i).inner_text()
                assert re.search(r"[一-鿿]", shown) and not set(SIMPLE) & set(shown), shown
            assert not page.evaluate(OVERFLOW), (text, width)
        blocked = page.locator("[data-answer]").nth(0).locator("[data-guard-chip]").inner_text()
        assert blocked.startswith(tw("Guardrail blocked: {title}", title="").split("：")[0]), blocked
        bad = page.evaluate(LEAKS, [SIMPLE])
        assert not bad, bad
        page.screenshot(path=str(SHOTS / f"ask-chips-{width}.png"), full_page=True)
    assert not errors, errors


if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    for width in WIDTHS:
        count, seen = shell(width)
        print(f"shell, {width} px: {count} pages, {seen} dictionary values seen")
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-tw-")
    env = {k: v for k, v in os.environ.items() if k not in ("MISTRAL_API_KEY", "V2_ICEBERG_SETTINGS_DIR", "CDE_TOKEN", "V2_TRACE_DIR",
                                                             "PHOENIX_COLLECTOR_ENDPOINT", "V2_GUARD_MODEL")}
    assert env.get("V2_PG_BIN"), "set V2_PG_BIN to the PostgreSQL bin folder"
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
        for width in WIDTHS:
            server_pages(url, width)
        print("Traditional Chinese: shell pages, Administration pages and Ask chips passed at 1440, 980 and 390 px.")
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
