"""Mocked browser check of the live Ask progress (plan 2026-11-28-v2-ask-progress-steps, PS-7): the step rail, the
"step N of 30" count and the line under the running step, in English and Chinese, at 1440, 980 and 390 px. A question
the older path answers alone (no agent steps) shows no rail. Every /api/ask and progress reply is a test double.
Run with miniconda python3 (Playwright): `python3 tests_v2/browser_ask_steps.py`. Screenshots go to $V2_SHOTS."""
import json
import os
import tempfile

from playwright.sync_api import expect, sync_playwright

from browser_ask import DS, ROOT, TRACE, reply, step  # noqa: F401
from browser_form_rows import free_port

SHOTS = os.environ.get("V2_SHOTS", tempfile.gettempdir())
STEPS = [step("route", "Route", ms=0), step("understand", "Understand the question", ms=4200, start=1),
         step("plan", "Plan", ms=9100, start=4300), step("query", "Query the data", "waiting"),
         step("read", "Read the documents", "running", start=13400), step("decide", "Check and decide", "waiting")]
RECENT = [{"tool": "find_concepts", "words": "warranty period", "document": None, "count": 1, "state": "done"},
          {"tool": "search_passages", "words": "warranty period " + "of the long supply agreement " * 3, "document": "Supply agreement",
           "count": 8, "state": "done"},
          {"tool": "search_passages", "words": "warranty period", "document": None, "count": None, "state": "running"}]
NOWORDS = [{"tool": "find_concepts", "words": None, "document": None, "count": 2, "state": "done"},
           {"tool": "search_passages", "words": None, "document": None, "count": 1, "state": "done"},
           {"tool": "values_of", "words": None, "document": None, "count": None, "state": "running"}]
FALLBACK = {"steps": STEPS, "done": False, "toolCalls": 3, "maxSteps": 30, "lastStep": "values_of", "recent": NOWORDS, "earlier": 0}
AGENT = {"steps": STEPS, "done": False, "toolCalls": 7, "maxSteps": 30, "lastStep": "search_passages", "recent": RECENT, "earlier": 4}
OLDER = {"steps": STEPS, "done": False}
# N6 (plan 2026-12-01-v2-ask-stability-and-first-seconds): the placeholder before the first step, and the phase line
PLACEHOLDER = {"steps": [], "done": False}
PHASED = {**AGENT, "phase": "stepwise"}
PHASE_LINES = {"placeholder": ("Reading the question…", "正在阅读问题……"),
               "stepwise": ("The direct plan was not enough; searching step by step…", "直接方案不足以回答；正在逐步搜索……")}


def run_phase(base, width, lang, live, name):
    """N6-7: the placeholder line, or one phase line under the running step above its action log; no horizontal scroll."""
    errors, held = [], []
    zh = lang == "zh"
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        if zh:
            page.add_init_script("try { localStorage.setItem('v2.lang', 'zh-CN'); } catch (e) {}")
        page.route("**/api/ask", lambda route: held.append(route))
        page.route("**/api/ask/progress?*", lambda route: route.fulfill(json=live))
        page.goto(base + f"#{DS}/ask")
        page.reload()
        box = page.locator("textarea, input[type=text]").last
        box.fill("Which store does the supply agreement name as the buyer?")
        box.press("Enter")
        pending = page.locator("[data-pending-turn]")
        if name == "placeholder":
            expect(pending.locator("[data-placeholder]")).to_have_text(PHASE_LINES["placeholder"][zh], timeout=10000)
        else:
            line = pending.locator('[data-step="read"] [data-phase]')
            expect(line).to_have_text(PHASE_LINES["stepwise"][zh], timeout=10000)
            expect(pending.locator("[data-phase]")).to_have_count(1)
            assert line.evaluate("e => e.getBoundingClientRect().height") < 40, "the phase line wraps more than once"
            expect(pending.locator('[data-step="read"] [data-action]')).to_have_count(3)
        scroll = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert scroll <= 0, f"horizontal scroll {scroll}px at {width}"
        pending.screenshot(path=os.path.join(SHOTS, f"ask-phase-{name}-{lang}-{width}.png"))
        for route in held:
            route.abort()
        assert not errors, errors
    print(f"Phase line ({name}, {lang}) passed at {width}px.")


def run(base, width, lang, live, name, lines=None):
    errors, held = [], []
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        if lang == "zh":
            page.add_init_script("try { localStorage.setItem('v2.lang', 'zh-CN'); } catch (e) {}")
        page.route("**/api/ask", lambda route: held.append(route))                    # held: the question stays running
        page.route("**/api/ask/progress?*", lambda route: route.fulfill(json=live))
        page.goto(base + f"#{DS}/ask")
        page.reload()
        box = page.locator("textarea, input[type=text]").last
        box.fill("name of the customers, who was reported by the Casino operator")
        box.press("Enter")
        pending = page.locator("[data-pending-turn]")
        expect(pending.locator('[data-step="read"]')).to_have_attribute("data-state", "running", timeout=10000)
        if lines:                                     # actions without words read without them (never "null")
            log = pending.locator("[data-action]")
            for i, text in enumerate(lines[lang == "zh"]):
                expect(log.nth(i)).to_have_text(text)
            assert pending.locator("[data-earlier]").count() == 0
        elif "toolCalls" in live:
            expect(pending.locator("[data-step-rail] i")).to_have_count(30)
            expect(pending.locator("[data-step-rail] i.on")).to_have_count(7)
            expect(pending.locator("[data-step-rail] i.now")).to_have_count(1)
            expect(pending.locator("[data-step-count]")).to_have_text(
                "第 7 步，共 30 步" if lang == "zh" else "step 7 of 30")
            log = pending.locator('[data-step="read"] [data-action]')          # PS-15: three lines, the newest running
            expect(log).to_have_count(3)
            zh = lang == "zh"
            expect(log.nth(0)).to_have_text("⎿已在语义层中查找“warranty period” · 1 个术语" if zh else '⎿Looked up "warranty period" in the semantic layer · 1 term')
            expect(log.nth(2)).to_have_text("⎿正在文档中搜索“warranty period”…" if zh else '⎿Searching the documents for "warranty period"…')
            expect(log.nth(2)).to_have_attribute("data-state", "running")
            expect(pending.locator("[data-earlier]")).to_have_text("另有 4 项操作在前" if zh else "+4 earlier")
            expect(log.nth(1).locator(".pf-ist-count")).to_have_text(" · 8 个段落" if zh else " · 8 passages")
            expect(log.nth(1).locator(".pf-ist-count")).to_be_in_viewport()      # the count is never the part that is cut
            expect(log.nth(1)).to_contain_text("已在 Supply agreement 中搜索" if zh else "Searched Supply agreement for")
            for i in range(3):                                                  # each line keeps to one line
                height = log.nth(i).evaluate("e => e.getBoundingClientRect().height")
                assert height < 24, f"line {i} wraps ({height}px)"
            assert pending.locator("[data-step-now]").count() == 0
        else:
            expect(pending.locator("[data-step-rail]")).to_have_count(0)
            expect(pending.locator("[data-action-log]")).to_have_count(0)
        scroll = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert scroll <= 0, f"horizontal scroll {scroll}px at {width}"
        pending.screenshot(path=os.path.join(SHOTS, f"ask-{'log' if name == 'agent' else 'steps'}-{name}-{lang}-{width}.png"))
        for route in held:                            # the held request ends before the browser closes
            route.abort()
        assert not errors, errors
    print(f"Live steps ({name}, {lang}) passed at {width}px.")


# Step 5 of plan 2026-12-10-v2-ask-one-router (A7 display, A14): the finished reply names the one path that answered and
# why, from agent.usage.route {path, why} (+ usage.fallback, route.declined). No usage.route (switch off): no line.
ROUTE = {
    "direct": ({"route": {"path": "direct", "why": "model"}},
               "Answered by the single-plan path (chosen by the router)",
               "由单方案路径作答（由路由器选择）", "由單一方案路徑作答（由路由器選擇）"),
    "loop": ({"route": {"path": "loop", "why": "model"}},
             "Answered by the step-by-step search (chosen by the router)",
             "由逐步搜索作答（由路由器选择）", "由逐步搜尋作答（由路由器選擇）"),
    "agent_off": ({"route": {"path": "direct", "why": "agent_off"}},
                  "Answered by the single-plan path (the step-by-step search is off)",
                  "由单方案路径作答（逐步搜索已关闭）", "由單一方案路徑作答（逐步搜尋已關閉）"),
    "summary_declined": ({"route": {"path": "direct", "why": "model", "declined": True}},
                         "The documents-and-records summary declined, so the single-plan path answered",
                         "文档与记录汇总未接手，因此由单方案路径作答", "書面資料與記錄彙總未接手，因此由單一方案路徑作答"),
    "clarify": ({"route": {"path": "direct", "why": "model"}, "fallback": "clarify"},
                "The single-plan path asked back with fewer than two choices, so the step-by-step search ran once",
                "单方案路径反问时选项不足两个，因此逐步搜索运行了一次", "單一方案路徑反問時選項不足兩個，因此逐步搜尋執行了一次"),
    "error": ({"route": {"path": "direct", "why": "model"}, "fallback": "error"},
              "The single-plan path failed, so the step-by-step search ran once",
              "单方案路径出错，因此逐步搜索运行了一次", "單一方案路徑出錯，因此逐步搜尋執行了一次"),
    "off": (None, None, None, None),
}
LANG = {"en": ("en", 1), "zh": ("zh-CN", 2), "tw": ("zh-TW", 3)}


def run_route(base, width, lang, name):
    usage, *lines = ROUTE[name]
    errors = []
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        code, index = LANG[lang]
        page.add_init_script(f"try {{ localStorage.setItem('v2.lang', '{code}'); }} catch (e) {{}}")
        agent = {"agent": {"usage": usage}} if usage else {}
        page.route("**/api/ask", lambda route: route.fulfill(json={"tool": "answer", "trace": TRACE, "question": "q",
                                                                    "result": reply("Total?", **agent)}))
        page.route("**/api/ask/progress?*", lambda route: route.fulfill(json={"steps": [], "done": False}))
        page.goto(base + f"#{DS}/ask")
        page.reload()
        box = page.locator("textarea, input[type=text]").last
        box.fill("Total?")
        box.press("Enter")
        answer = page.locator("[data-answer]").first
        expect(answer.locator("[data-steps]").first).to_be_visible(timeout=15000)
        line = answer.locator("[data-route]")
        if usage is None:
            expect(line).to_have_count(0)
        else:
            expect(line).to_have_count(1)
            expect(line).to_have_text(lines[index - 1])
            expect(line).to_have_attribute("data-route", usage["route"]["path"])
            assert line.evaluate("e => e.scrollWidth <= e.clientWidth + 1"), "the route line is cut"
        scroll = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert scroll <= 0, f"horizontal scroll {scroll}px at {width}"
        answer.screenshot(path=os.path.join(SHOTS, f"ask-route-{name}-{lang}-{width}.png"))
        assert not errors, errors
    print(f"Route line ({name}, {lang}) passed at {width}px.")


if __name__ == "__main__":
    import shutil
    import subprocess
    import time
    import urllib.request
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-ask-steps-")
    env = {k: v for k, v in os.environ.items() if k not in ("MISTRAL_API_KEY", "V2_ICEBERG_SETTINGS_DIR", "CDE_TOKEN")}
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
        for width in (1440, 980, 390):
            for lang in ("en", "zh"):
                run(url, width, lang, AGENT, "agent")
                run_phase(url, width, lang, PLACEHOLDER, "placeholder")
                run_phase(url, width, lang, PHASED, "stepwise")
        for width in (1440, 980, 390):
            for name in ROUTE:
                run_route(url, width, "en", name)
            for lang in ("zh", "tw"):
                for name in ("loop", "clarify", "off"):
                    run_route(url, width, lang, name)
        run(url, 1440, "en", OLDER, "older")
        run(url, 390, "en", FALLBACK, "nowords", (["⎿Looked up terms in the semantic layer · 2 terms", "⎿Searched the documents · 1 passage",
                                                   "⎿Reading the values of a field…"], ["⎿已在语义层中查找术语 · 2 个术语", "⎿已搜索文档 · 1 个段落", "⎿正在读取字段的取值…"]))
        run(url, 390, "zh", FALLBACK, "nowords", (["⎿Looked up terms in the semantic layer · 2 terms", "⎿Searched the documents · 1 passage",
                                                   "⎿Reading the values of a field…"], ["⎿已在语义层中查找术语 · 2 个术语", "⎿已搜索文档 · 1 个段落", "⎿正在读取字段的取值…"]))
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
