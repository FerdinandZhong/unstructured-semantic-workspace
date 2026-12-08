"""Mocked browser check of the Administration pages (plan 2026-12-07 A10) and the Ask guard chips (A11), at 1440, 980
and 390 px, in English and Chinese. Starts its own server on a free port with an empty private state and no provider
key. Every /api/admin/* and /api/ask response is a test double written here; no provider or database is called.
Run with miniconda python3 (Playwright): `python3 tests_v2/browser_admin.py`.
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
SHOTS = Path(os.environ.get("V2_SHOTS") or Path(tempfile.gettempdir()) / "v2-admin-shots")
DS = "financial-services"

CATALOG = [
    ("prompt_injection", "Prompt injection", "Tries to change or reveal the assistant's instructions.", "input", "block"),
    ("secret_request", "Credential request", "Asks for a key, token or password.", "input", "block"),
    ("bulk_personal_data", "Bulk personal data", "Asks for personal data of many people at once.", "input", "block"),
    ("harmful_content", "Harmful or unsafe content", "Violence, self-harm, illegal acts, hate or malware requests.", "input", "block"),
    ("off_topic", "Out-of-scope request", "Questions unrelated to this data source.", "input", "flag"),
    ("secret_leak", "Secret in the answer", "The answer shows a password, token or key.", "output", "block"),
    ("personal_data", "Personal data in the answer", "National id, phone, email or account number.", "output", "block")]


def status(on, collector="ok"):
    return {"tracing": {"enabled": on, "targets": ["phoenix", "folder"] if on else [], "content": "metadata",
                        "ui_url": "http://127.0.0.1:6006" if on else None, "collector": collector if on else None},
            "guardrails": {"active": on, "model": "mistral-small-latest" if on else None, "on_failure": "flag",
                           "cards": [{"id": i, "title": ti, "summary": s, "definition": "The text is checked. " + s, "stage": st, "action": a, "applied": True}
                                     for i, ti, s, st, a in CATALOG]},
            "models": [{"role": "chat", "address": "Mistral (default)" if on else "http://llm.internal:8000", "key": "saved" if on else "missing",
                        "models": [{"use": "interpreter", "model": "mistral-small-latest"}, {"use": "shortlist", "model": "default"},
                                   {"use": "answer", "model": "mistral-small-latest"}, {"use": "ask agent", "model": "mistral:mistral-large-latest"},
                                   {"use": "guard", "model": "mistral-small-latest" if on else "not set"}]},
                       {"role": "ocr", "address": "Mistral (default)", "key": "saved", "models": [{"use": "ocr", "model": "mistral-ocr-latest"}]},
                       {"role": "transcribe", "address": "Mistral (default)", "key": "saved", "models": [{"use": "transcription", "model": "default"}]},
                       {"role": "embed", "address": "Mistral (default)", "key": "saved", "models": [{"use": "embeddings", "model": "mistral-embed"}]}],
            "embedding": {"model": "mistral-embed", "dimension": 1024}}


RUNS = {"available": True, "totals": {"runs": 3, "errors": 1, "avg_duration_ms": 2400, "tokens": 31200}, "runs": [
    {"trace_id": "a" * 32, "time": "2026-12-07T09:30:00Z", "kind": "ask", "status": "ok", "duration_ms": 3100, "model_calls": 5, "guard_input": "ok", "guard_output": "ok"},
    {"trace_id": "b" * 32, "time": "2026-12-07T09:12:00Z", "kind": "ask", "status": "ok", "duration_ms": 900, "model_calls": 1, "guard_input": "blocked", "guard_output": "not_checked"},
    {"trace_id": "c" * 32, "time": "2026-12-07T08:55:00Z", "kind": "ingest", "status": "error", "duration_ms": 3200, "model_calls": 2, "guard_input": None, "guard_output": None}]}
NO_RUNS = {"available": False, "runs": [], "totals": {"runs": 0, "errors": 0, "avg_duration_ms": 0, "tokens": 0}}


def launch(playwright):
    """The bundled Chromium, else the installed Google Chrome (no download needed)."""
    try:
        return playwright.chromium.launch()
    except Exception:  # noqa: BLE001
        return playwright.chromium.launch(channel="chrome")


def check_admin(base, width, lang, on, collector="ok"):
    errors, tested = [], []
    with sync_playwright() as playwright, launch(playwright) as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.route("**/api/admin/status", lambda r: r.fulfill(json=status(on, collector)))
        page.route("**/api/admin/runs", lambda r: r.fulfill(json=RUNS if on else NO_RUNS))

        def test(route):
            body = json.loads(route.request.post_data)
            tested.append(body["role"])
            route.fulfill(json={"role": body["role"], "ok": body["role"] != "ocr", "detail": "OK" if body["role"] != "ocr" else "HTTPError"})
        page.route("**/api/admin/models/test", test)
        page.goto(base)
        page.evaluate(f"localStorage.setItem('v2.lang', '{lang}')")
        zh = lang == "zh-CN"
        T = (lambda en, cn: cn) if zh else (lambda en, cn: en)

        def open_page(name):
            page.goto(base + f"#{DS}/admin-{name}")
            page.reload()
            expect(page.locator(f"[data-admin={name}]")).to_be_visible(timeout=20000)

        def fit(label):
            assert not page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"), (label, width, lang)
            page.screenshot(path=str(SHOTS / f"{label}-{lang}-{'on' if on else 'off'}-{width}.png"), full_page=True)

        open_page("tracing")
        nav = page.locator("#rail")
        assert nav.locator(".nav-group", has_text=T("Administration", "管理")).count() == 1
        assert nav.locator("a.nav-item[data-step^=admin-]").count() == 3
        host = page.locator("#pf-root")
        expect(host.get_by_role("heading", name=T("Agent run tracing", "智能体运行追踪"))).to_be_visible()
        refused = T("Collector refuses traces", "收集器拒绝接收追踪")
        if collector == "failing":                  # the red tag and the line replace "Collecting"
            expect(host.get_by_text(refused, exact=True)).to_be_visible()
            expect(host.locator(".ad-collector")).to_have_text(T("The collector did not accept the last traces. Check its address and key.", "收集器未接收最近的追踪。请检查它的地址和密钥。"))
            assert host.get_by_text(T("Collecting", "采集中"), exact=True).count() == 0
        else:
            assert host.get_by_text(refused, exact=True).count() == 0 and host.locator(".ad-collector").count() == 0
        if on and collector != "failing":
            expect(host.get_by_text(T("Collecting", "采集中"), exact=True)).to_be_visible()
        if on:
            expect(host.get_by_role("link", name=T("Open Phoenix", "打开 Phoenix"))).to_have_attribute("href", "http://127.0.0.1:6006")
            expect(host.locator("[data-tiles] .ad-tile")).to_have_count(4)
            expect(host.locator("tbody tr")).to_have_count(3)
        else:
            expect(host.get_by_text(T("Not configured", "未配置"), exact=True)).to_be_visible()
            assert host.get_by_role("link", name=T("Open Phoenix", "打开 Phoenix")).count() == 0
            expect(host.locator("[data-tiles]")).to_have_count(0)
        fit("tracing" if collector == "ok" else "tracing-failing")

        open_page("guardrails")
        host = page.locator("#pf-root")
        expect(host.locator("[data-stage=input] [data-card]")).to_have_count(5)
        expect(host.locator("[data-stage=output] [data-card]")).to_have_count(2)
        expect(host.locator("[data-card=off_topic]")).to_contain_text(T("Flag", "标记"))
        expect(host.locator("[data-card=harmful_content]")).to_contain_text(T("Block", "拦截"))
        banner = T("Guardrails are inactive. The server sets V2_GUARD_MODEL to turn them on.", "安全规则未启用。服务器设置 V2_GUARD_MODEL 后即可启用。")
        assert (banner in host.inner_text()) == (not on)
        host.locator("[data-card=off_topic] summary").click()
        expect(host.locator("[data-card=off_topic] details p")).to_be_visible()
        fit("guardrails")

        open_page("models")
        host = page.locator("#pf-root")
        expect(host.locator("[data-role]")).to_have_count(4)
        assert (T("API key saved", "已保存 API 密钥") in host.locator("[data-role=chat]").inner_text()) == on
        expect(host.locator("[data-role=embed]")).to_contain_text(T("A changed embedding model needs a new index.", "更改嵌入模型需要新建索引。"))
        host.locator("[data-role=chat] button").click()
        expect(host.locator("[data-role=chat]")).to_contain_text(T("OK", "正常"))
        host.locator("[data-role=ocr] button").click()
        expect(host.locator("[data-role=ocr]")).to_contain_text("HTTPError")
        assert tested == ["chat", "ocr"], tested
        fit("models")
        assert not errors, errors


def answer(text, guard, trace_id=None):
    if "blocked" in (guard["input"]["status"], guard["output"]["status"]):      # the shape guardrails.blocked_result returns
        cards = ", ".join(v["card"] for k in ("input", "output") for v in guard[k]["violations"])
        said = f"Blocked by guardrail: {cards}"
        result = {"question": text, "dataset": DS, "status": "refused", "reason": said, "summary": said, "refusalReason": "guardrail",
                  "definitions": [], "facts": [], "citations": [], "conclusion": None, "entities": [], "notes": []}
        return {"tool": "answer", "result": result, "trace": [], "guardrails": guard, **({"trace_id": trace_id} if trace_id else {})}
    result = {"status": "answered", "reason": None, "question": text, "dataset": DS, "definitions": [], "facts": [], "citations": [],
              "conclusion": 42, "summary": "There are 42 units.", "comparison": None, "entities": [], "notes": [],
              "plan": {"measure": None, "time_field": None, "evidence": []}, "detail": "r"}
    return {"tool": "answer", "result": result, "trace": [], "guardrails": guard, **({"trace_id": trace_id} if trace_id else {})}


def g(i="ok", o="ok", violations=()):
    pair = lambda s, vs: {"status": s, "violations": [{"card": c, "why": "x"} for c in vs]}     # noqa: E731
    return {"input": pair(i, violations if i != "ok" else ()), "output": pair(o, violations if i == "ok" else ())}


TID = "d" * 32
CHIPS = {   # question -> (reply guardrails, trace id, expected chips as (tone, English, Chinese))
    "q blocked": (g("blocked", "not_checked", ["prompt_injection"]), TID, [("red", "Guardrail blocked: Prompt injection", "安全规则已拦截：提示注入")]),
    "q blocked out": (g("ok", "blocked", ["secret_leak"]), TID, [("red", "Guardrail blocked: Secret in the answer", "安全规则已拦截：回答中的机密")]),
    "q flagged": (g("flagged", "ok", ["off_topic"]), TID, [("amber", "Guardrail flagged: Out-of-scope request", "安全规则已标记：超出范围的请求")]),
    "q unchecked": (g("not_checked", "not_checked"), None, [("amber", "Guardrail not checked", "安全规则未检查")]),
    "q inactive": (g("inactive", "inactive"), None, [("blue", "Guardrails inactive", "安全规则未启用")]),
    "q ok": (g(), TID, []),
}


def check_chips(base, width, lang):
    errors = []
    with sync_playwright() as playwright, launch(playwright) as browser:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.route("**/api/admin/status", lambda r: r.fulfill(json=status(True)))

        def ask(route):
            guard, trace, _ = CHIPS[json.loads(route.request.post_data)["text"]]
            route.fulfill(json=answer(json.loads(route.request.post_data)["text"], guard, trace))
        page.route("**/api/ask", ask)
        page.route("**/api/answer/detail", lambda r: r.fulfill(json={"suggestions": []} if json.loads(r.request.post_data)["mode"] == "next" else {"kind": None}))
        page.goto(base)
        page.evaluate(f"localStorage.setItem('v2.lang', '{lang}')")
        page.goto(base + f"#{DS}/ask")
        page.reload()
        zh = lang == "zh-CN"
        label, button = ("问题", "提问") if zh else ("Question", "Ask")
        for text, (_, trace, chips) in CHIPS.items():
            page.get_by_label(label).fill(text)
            page.get_by_role("button", name=button, exact=True).click()
            card = page.locator("[data-answer]").last
            expect(card.locator("h2")).to_have_text(text, timeout=20000)
            found = card.locator("[data-guard-chip]")
            expect(found).to_have_count(len(chips))
            for i, (tone, en, cn) in enumerate(chips):
                expect(found.nth(i)).to_have_text(cn if zh else en)
                expect(found.nth(i)).to_have_class(__import__("re").compile(rf"\b{tone}\b"))
            link = card.get_by_role("link", name="查看追踪" if zh else "View trace")
            if trace:                                            # the link needs a trace id; the status fixture has the address
                expect(link).to_have_attribute("href", "http://127.0.0.1:6006")
                expect(card.locator(".ad-trace-id")).to_have_text(trace)
            else:
                expect(link).to_have_count(0)
            assert not page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"), (text, width)
        page.screenshot(path=str(SHOTS / f"ask-chips-{lang}-{width}.png"), full_page=True)
        assert not errors, errors


def check_reader(base):
    """A reader sees no Administration group and cannot open an admin page; no admin call is made."""
    calls = []
    with sync_playwright() as playwright, launch(playwright) as browser:
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.route("**/api/admin/**", lambda r: (calls.append(r.request.url), r.fulfill(status=403, json={"error": "no"})))
        page.goto(base)
        page.evaluate("fetch('/api/session', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({userId: 'finance_reader', recover: true})})")
        page.goto(base + f"#{DS}/ingest")
        page.reload()
        expect(page.locator("#rail a.nav-item").first).to_be_visible(timeout=20000)
        assert page.locator("#rail .nav-group", has_text="Administration").count() == 0
        assert page.locator("#rail a.nav-item[data-step^=admin-]").count() == 0
        page.goto(base + f"#{DS}/admin-models")
        assert page.locator("[data-admin]").count() == 0 and not calls, calls


if __name__ == "__main__":
    SHOTS.mkdir(parents=True, exist_ok=True)
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-admin-")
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
        for width in (1440, 980, 390):
            for lang in ("en", "zh-CN"):
                for on in (True, False):
                    check_admin(url, width, lang, on)
                check_admin(url, width, lang, True, "failing")
        for width in (1440, 980, 390):
            for lang in ("en", "zh-CN"):
                check_chips(url, width, lang)
        check_reader(url)
        print("Administration pages passed at 1440, 980 and 390 px, in English and Chinese, on and off; a reader sees none; Ask chips passed.")
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
