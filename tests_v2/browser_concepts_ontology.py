"""Mocked browser check of the Concepts step of 28 November 2026 (plan docs/plans/2026-11-28-v2-concepts-gates-ontology.md):
gate status and entity type on the concepts (CG-A1, A2, A6, A7, A9, A10 side), the gate override in Approve all (A1, A2, A3),
the Ontology lens with its list and graph (CG-B7, B8, B9, B10), at 1440, 980 and 390 px in English and Simplified Chinese
(CG-A11).

Starts its own server on a free port with an empty state and V2_FOUNDATION=1, no provider key. The catalog, the added
ontology and the approve-all route are test doubles. Screenshots go to SHOTS when set.
Run with miniconda python3 (Playwright): `python3 tests_v2/browser_concepts_ontology.py`.
"""
import json
import os
import re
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


def concept(ident, label, status, entity, gate=None, early=None, passages=1):
    return {"id": ident, "label": label, "definition": f"{label} as the documents state it.", "synonyms": [], "examples": [],
            "origin": "document", "type": "measure", "unit": "days", "links": [], "status": status, "entityType": entity,
            "evidence": {"catalog_version": "cat-1", "chunks": [f"{ident}-{n}" for n in range(passages)]},
            "evidenceDetail": [{"chunkId": f"{ident}-{n}", "sourceId": SRC, "quote": f"{label}: stated in passage {n + 1}."} for n in range(passages)],
            **({"gate": gate} if gate else {}), **({"approvedBeforeGate": early} if early else {})}


def gate(documents, attaches, waits):
    return {"documents": documents, "minimum": 3, "attaches": attaches, "typed": "value with a unit", "passed": False, "waits": waits}


def catalog(only_waiting=False):
    rows = [concept("w1", "Warranty duration", "candidate", "SalesOrder", gate(2, "SalesOrder", "recurs in 2 of 3 documents")),
            concept("w2", "Spare part lead time", "candidate", None, gate(1, None, "recurs in 1 of 3 documents; attaches to nothing"))]
    if not only_waiting:
        rows = [concept("p1", "Payment term", "proposed", "SalesOrder"), concept("p2", "Credit limit", "proposed", "Customer"),
                concept("p3", "Late fee", "proposed", None), *rows,
                concept("e1", "Delivery window", "corrected", "SalesOrder", early={"actor": "admin", "at": "2026-11-28T09:00:00+00:00"})]
    return {"version": "cat-1", "concepts": rows, "empty": False, "editable": True}


def rel(name, target, mark="given", basis=None, concepts=(), passages=0, entity=False):
    return {"name": name, "target": target, "entity": entity, "mark": mark, "basis": basis, "concepts": list(concepts), "description": None,
            "evidence": [{"conceptId": c, "chunkId": f"{c}-{n}", "sourceId": SRC, "quote": f"Passage {n + 1} behind {name}."}
                         for c in concepts for n in range(passages)]}


def ontology(status="accepted", nothing=False):
    if status != "accepted":
        return {"dataset": DS, "version": "cat-1", "status": status, "canDownload": False, "entityTypes": [], "valueTypes": [],
                "reasons": ["the ontology failed its checks: Warranty.months names an unknown value type"] if status == "rejected" else [],
                "counts": {"givenEntityTypes": 0, "addedEntityTypes": 0, "addedLinks": 0, "statedLinks": 0, "structureLinks": 0, "addedValueTypes": 0}}
    given = [{"name": n, "mark": "given", "description": None, "identity": ["nr"], "extends": [], "concepts": [],
              "relationships": [rel("nr", "Integer"), *([rel("placed_by", "Customer", entity=True)] if n == "SalesOrder" else [])]}
             for n in ("Customer", "SalesOrder", "Product")]
    added = [] if nothing else [
        {"name": "Warranty", "mark": "added", "description": "A warranty the documents state.", "identity": ["document"], "extends": [],
         "concepts": ["w1"], "relationships": [rel("document", "String", "added", "structure"),
                                               rel("months", "MonthCount", "added", "stated", ["w1"], 2),
                                               rel("for_order", "SalesOrder", "added", "structure", entity=True),
                                               rel("covers", "Product", "added", "stated", ["w1"], 1, entity=True)]},
        {"name": "Claim", "mark": "added", "description": None, "identity": ["document"], "extends": [], "concepts": ["w2"],
         "relationships": [rel("document", "String", "added", "structure"), rel("under", "Warranty", "added", "structure", entity=True)]}]
    return {"dataset": DS, "version": "cat-1", "status": "accepted", "canDownload": True, "reasons": [],
            "entityTypes": given + added, "valueTypes": [{"name": "MonthCount", "mark": "given" if nothing else "added", "concepts": []}],
            "counts": {"givenEntityTypes": 3, "addedEntityTypes": 0 if nothing else 2, "addedLinks": 0 if nothing else 6,
                       "statedLinks": 0 if nothing else 2, "structureLinks": 0 if nothing else 4, "addedValueTypes": 0 if nothing else 1}}


def run(base, width, lang="en", scenario="main"):
    errors, posts = [], []
    zh = lang != "en"
    word = (lambda en, cn: cn if zh else en)
    state = {"catalog": catalog(only_waiting=scenario == "waiting"), "ontology": scenario if scenario in ("none", "empty", "rejected", "no-foundation") else "accepted"}

    def approve(route):
        body = json.loads(route.request.post_data)
        posts.append(body)
        waiting = [c for c in state["catalog"]["concepts"] if c["status"] == "candidate" and c["gate"]["waits"]]
        todo = [c for c in state["catalog"]["concepts"] if c["id"] in body["items"] and c["status"] == "proposed"]
        early = [c for c in waiting if c["id"] in body["items"]] if body.get("overrideGates") is True else []
        for c in todo + early:
            c["status"] = "corrected"
        for c in early:
            c["approvedBeforeGate"] = {"actor": "admin", "at": "2026-11-28T12:00:00+00:00"}
        left = [c for c in waiting if c not in early and c["id"] in body["items"]]
        route.fulfill(json={"approved": len(todo) + len(early), "revisions": [1], "skipped": {"rejected": 0, "approved": 0, **({"waiting": len(left)} if left else {})},
                            **({"beforeGate": len(early)} if early else {})})

    def onto(route):
        status = state["ontology"]
        route.fulfill(json=ontology(status if status != "no-foundation" else "no-foundation", nothing=scenario == "nothing"))

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_init_script(f"try {{ localStorage.setItem('v2.lang', '{lang}'); }} catch (e) {{}}")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route(re.compile(r".*/api/catalog\?.*"), lambda route: route.fulfill(json=state["catalog"]))
        page.route(re.compile(r".*/api/catalog-ontology\?.*"), onto)
        page.route("**/api/catalog-correction/approve-all", approve)
        page.goto(base + f"#{DS}/concepts")
        page.reload()
        tag = f"{width}-{lang}-{scenario}"
        shot = lambda name: SHOTS and page.screenshot(path=f"{SHOTS}/{name}-{tag}.png", full_page=True)
        button = page.locator("[data-approve-all]")
        expect(button).to_be_visible(timeout=30000)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "horizontal page scroll"

        if scenario == "waiting":     # CG-A2: only waiting candidates: no dead end
            expect(button).to_have_text(word("Approve all concepts", "批准全部概念"))
            expect(button).to_be_enabled()
            button.click()
            dialog = page.locator("dialog[open]")
            expect(dialog).to_contain_text(word("Nothing can be approved without the override.", "不选择提前批准，就没有可批准的概念。"))
            confirm = dialog.locator("[data-approve-confirm]")
            expect(confirm).to_be_disabled()
            dialog.locator("[data-approve-override]").check()
            expect(confirm).to_be_enabled()
            shot("approve-dialog-override")
            dialog.get_by_role("button", name=word("Cancel", "取消")).click()
            assert not posts and not errors, (posts, errors)
            return print(f"Only waiting candidates passed at {width}px ({lang}).")

        if scenario in ("none", "empty", "rejected", "no-foundation", "nothing"):    # CG-B10
            page.get_by_role("group", name=word("Concepts or ontology", "概念或本体")).get_by_role("button", name=word("Ontology", "本体"), exact=True).click()
            box = page.locator(f"[data-onto-state='{'nothing' if scenario == 'nothing' else scenario}']")
            expect(box).to_be_visible()
            if scenario == "none":
                expect(box).to_contain_text(word("Approve concepts, then build the catalog", "先批准概念，再构建目录"))
            if scenario == "empty":
                expect(box).to_contain_text(word("No concept is approved", "没有已批准的概念"))
            if scenario == "rejected":
                expect(box).to_contain_text("Warranty.months")
                expect(box).to_contain_text(word("was rejected", "被拒绝"))
            if scenario == "no-foundation":
                expect(box).to_contain_text(word("no given ontology", "没有给定的本体"))
            if scenario == "nothing":
                expect(box).to_contain_text(word("added nothing", "没有新增内容"))
            expect(page.locator("[data-onto-download]")).to_have_count(0)
            shot(f"ontology-state-{scenario}")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "horizontal page scroll"
            assert not errors, errors
            return print(f"Ontology state {scenario} passed at {width}px ({lang}).")

        # CG-A1: the button counts what it can approve (3 proposed), not the 2 candidates that wait
        expect(button).to_have_text(word("Approve all concepts · 3", "批准全部概念 · 3"))
        # CG-A6, A7: a waiting candidate shows its gate and the entity type; every card shows an entity type
        page.get_by_role("button", name=re.compile("Warranty duration|Warranty duration")).first.click()
        detail = page.locator("article.pf-detail")
        expect(detail.locator("[data-gate]")).to_contain_text(word("Stated in 2 of 3 documents", "已在 2 份文档中陈述（规则要求 3 份）"))
        expect(detail.locator("[data-gate]")).to_contain_text(word("Attaches to SalesOrder", "归属于 SalesOrder"))
        expect(detail.locator("[data-entity-type]")).to_contain_text("SalesOrder")
        page.get_by_role("button", name=re.compile("Spare part lead time")).first.click()
        expect(detail.locator("[data-gate]")).to_contain_text(word("Stated in 1 of 3 documents", "已在 1 份文档中陈述（规则要求 3 份）"))
        expect(detail.locator("[data-gate]")).to_contain_text(word("Attaches to no entity type", "没有归属的实体类型"))
        expect(detail.locator("[data-entity-type]")).to_contain_text(word("No entity type", "无实体类型"))
        shot("concepts-candidate-card")
        page.get_by_role("button", name=re.compile("Delivery window")).first.click()
        expect(detail).to_contain_text(word("Approved before the gate", "已在达到门槛前批准"))
        # the Entity type filter narrows the list and the count
        select = page.get_by_label(word("Entity type", "实体类型"))
        select.select_option(label=word("No entity type · 2", "无实体类型 · 2"))
        expect(page.locator("ul.pf-list li")).to_have_count(2)
        expect(page.locator(".pf-meta-line")).to_contain_text(word("showing 2", "显示 2"))
        select.select_option(label=word("SalesOrder · 3", "SalesOrder · 3"))
        expect(page.locator("ul.pf-list li")).to_have_count(3)
        select.select_option(index=0)
        expect(page.locator("ul.pf-list li")).to_have_count(6)

        # CG-A1: approve all without the override; the message names what waited
        button.click()
        dialog = page.locator("dialog[open]")
        override = dialog.locator("[data-approve-override]")
        expect(override).to_be_visible()
        expect(dialog.locator("[data-approve-waiting]")).to_contain_text(word("stated in fewer documents than the rule asks for", "出现的文档数少于规则要求"))
        expect(dialog.get_by_text(word("Also approve 2 candidates that wait for more documents", "同时批准 2 个等待更多文档的候选"))).to_be_visible()
        expect(override).not_to_be_checked()
        shot("approve-dialog")
        dialog.locator("[data-approve-confirm]").click()
        expect(page.locator("[data-approve-done]")).to_contain_text(word("Approved 3.", "已批准 3 项。"))
        expect(page.locator("[data-approve-done]")).to_contain_text(word("2 candidates wait for more documents", "2 个候选在等待更多文档"))
        assert posts[0]["items"] == ["p1", "p2", "p3", "w1", "w2"] and "overrideGates" not in posts[0], posts
        expect(button).to_have_text(word("Approve all concepts", "批准全部概念"))      # only waiting ones are left
        # CG-A3: the admin ticks the override
        button.click()
        dialog = page.locator("dialog[open]")
        dialog.locator("[data-approve-override]").check()
        expect(dialog.locator("[data-approve-confirm]")).to_have_text(word("Approve 2", "批准 2 项"))
        dialog.locator("[data-approve-confirm]").click()
        expect(page.locator("[data-approve-done]")).to_contain_text(word("2 of them before the gate", "其中 2 个在达到门槛前批准"))
        assert posts[1]["overrideGates"] is True and posts[1]["items"] == ["w1", "w2"], posts
        page.get_by_role("button", name=re.compile("Warranty duration")).first.click()
        expect(detail).to_contain_text(word("Approved before the gate", "已在达到门槛前批准"))
        shot("concepts-list")

        # CG-B7: Ontology lens, list
        lens = page.get_by_role("group", name=word("Concepts or ontology", "概念或本体"))
        lens.get_by_role("button", name=word("Ontology", "本体"), exact=True).click()
        table = page.locator("[data-onto-added-table]")
        expect(table).to_be_visible()
        expect(table.locator("tbody tr")).to_have_count(8)           # 2 added entity types and 6 added links
        expect(page.locator("[data-onto-counts]")).to_contain_text(word("3 given", "3 个给定") )
        expect(page.locator("[data-onto-counts]")).to_contain_text(word("2 added entity types", "2 个新增实体类型"))
        expect(page.locator("[data-onto-counts]")).to_contain_text(word("6 added links", "6 条新增链接"))
        row = table.locator("tbody tr", has_text="months")
        expect(row).to_contain_text(word("Warranty duration", "Warranty duration"))
        expect(row).to_contain_text(word("2 passages", "2 个段落"))
        expect(table.locator("tbody tr", has_text="for_order")).to_contain_text(word("Structure", "结构"))
        row.get_by_role("button").first.click()
        expect(page.locator("[data-onto-evidence]")).to_contain_text("Passage 1 behind months")
        shot("ontology-list")
        # CG-B9: three downloads
        links = page.locator("[data-onto-download] a")
        expect(links).to_have_count(3)
        hrefs = [links.nth(i).get_attribute("href") for i in range(3)]
        assert all("/api/catalog-ontology/download?" in h and f"dataset={DS}" in h for h in hrefs) and [h.split("file=")[1] for h in hrefs] == [
            "ontology", "model-mapping", "evidence-mapping"], hrefs
        # CG-B8: Ontology lens, graph
        page.get_by_role("group", name=word("Concept view", "概念视图")).get_by_role("button", name=word("Graph", "图"), exact=True).click()
        if width <= 520:        # a phone: the graph falls back to the list
            expect(page.locator("[data-onto-added-graph]")).to_have_count(0)
            expect(page.locator("[data-onto-phone-note]")).to_be_visible()
            expect(table).to_be_visible()
            shot("ontology-graph")
        else:
            graph = page.locator("[data-onto-added-graph]")
            expect(graph).to_be_visible()
            expect(graph.locator(".react-flow__node")).to_have_count(5, timeout=15000)
            expect(graph.locator(".react-flow__node.added, .react-flow__node .added")).to_have_count(2)
            expect(graph.locator("[data-quiet]")).to_have_count(3)
            expect(page.locator("[data-onto-legend]")).to_be_visible()
            expect(page.locator("[data-onto-legend]")).to_contain_text(word("Stated by documents", "文档所述"))
            expect(page.locator("[data-onto-legend]")).to_contain_text(word("Structure", "结构"))
            expect(page.locator("[data-onto-note]")).to_contain_text(word("not changed here", "在此不会被更改"))
            href = page.locator("[data-onto-note] a").get_attribute("href")
            assert href.endswith(f"#{DS}/model/ontology"), href
            graph.locator(".react-flow__node", has_text="Warranty").click()
            expect(page.locator("[data-onto-evidence]")).to_contain_text("Passage 1 behind months")
            shot("ontology-graph")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "horizontal page scroll"
        assert not errors, errors
        print(f"Concepts and ontology passed at {width}px ({lang}).")


def step2(base):
    """The link on the Ontology lens opens step 2 on its Ontology tab."""
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(base + f"#{DS}/model/ontology")
        page.reload()
        expect(page.locator("[data-ontology]")).to_be_visible(timeout=30000)
        print("Step 2 opens on the Ontology tab passed.")


if __name__ == "__main__":
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-concepts-ontology-")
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
        for scenario in ("waiting", "none", "empty", "rejected", "no-foundation", "nothing"):
            run(url, 1440, scenario=scenario)
        for scenario in ("waiting", "none", "rejected"):
            run(url, 390, scenario=scenario)
        run(url, 1440, "zh-CN", "waiting")
        run(url, 1440, "zh-CN", "rejected")
        run(url, 980, "zh-CN", "none")
        step2(url)
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
