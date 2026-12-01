"""Mocked browser check of OF-45 (Evidence shows a cut table as a table) and OF-46 (Ontology tab of the Model step),
at 1440, 980 and 390 px, in English and once in Simplified Chinese.

Starts its own server on a free port with an empty state and V2_FOUNDATION=1, no provider key. The passages and links
are test doubles; /api/ontology is the real read route over the given foundation files.
Run with miniconda python3 (Playwright): `python3 tests_v2/browser_tables_ontology.py`.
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
DS = "manufacturing"
SRC = f"{DS}:source:MFG-101"
NUMBER = f"{DS}:definition:adventureworks_manufacturing_demo/field/Production_Product/ProductNumber"
TEXTS = [
    ("text", "Intro prose of the contract."),
    ("field", "合同编号: SC-1"),
    ("field", "买受人: Buyer A"),
    ("text", "Some prose before the table.\n\n## 一、标的物 · 第1行: Alpha | BK-1"),
    ("field", "名称: Alpha"), ("field", "规格型号: BK-1"), ("field", "生产厂家: 出卖人"), ("field", "数量: 2"),
    ("text", "## 一、标的物 · 第2行: Beta | FR-2"),
    ("field", "名称: Beta"), ("field", "规格型号: FR-2"), ("field", "数量: 3"),     # no maker: a blank cell was dropped
    ("field", "总计: 5"),
    ("text", "## 二、质量标准"),
]
CHUNKS = {"chunks": [{"chunk_id": f"c{i}", "source_id": SRC, "order": i, "page": 0, "element_kind": kind, "text": text}
                     for i, (kind, text) in enumerate(TEXTS)]}


def link(i):
    linked = TEXTS[i][1].startswith("规格型号")
    return {"source_id": SRC, "chunk_id": f"c{i}", "definition_id": NUMBER if linked else None,
            "relation": "states_value_of" if linked else "none", "stated_value": TEXTS[i][1].split(": ")[-1] if linked else None,
            "status": "proposed", "notes": {}, "entity_keys": []}


LINKS = "".join(json.dumps(link(i)) + "\n" for i in range(len(TEXTS)))


HALF = """names => {
  const box = document.querySelector('[data-ontology] .react-flow').getBoundingClientRect();
  return [...document.querySelectorAll('[data-ontology] .react-flow__node')].filter(n => !names || names.includes(n.dataset.id)).filter(n => {
    const r = n.getBoundingClientRect();
    const inside = r.left >= box.left - 1 && r.right <= box.right + 1 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1;
    const outside = r.right <= box.left || r.left >= box.right || r.bottom <= box.top || r.top >= box.bottom;
    return names ? !inside : !inside && !outside;
  }).map(n => n.dataset.id);
}"""


def half_cards(page, names=None):
    """Cards cut by the canvas edge; with names, the named cards not wholly in view."""
    return page.evaluate(HALF, names)


def run(base, width, lang="en"):
    errors = []
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.add_init_script(f"try {{ localStorage.setItem('v2.lang', '{lang}'); }} catch (e) {{}}")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/evidence-links/export?*", lambda route: route.fulfill(body=LINKS, content_type="application/x-ndjson"))
        page.route("**/api/chunks?*", lambda route: route.fulfill(json=CHUNKS))
        zh = lang != "en"
        page.goto(base + f"#{DS}/evidence/MFG-101")
        page.reload()
        reading = page.get_by_role("button", name="阅读" if zh else "Reading")
        expect(reading.first).to_be_visible(timeout=30000)
        reading.first.click()
        table = page.locator("table[data-passage-table]")
        expect(table).to_have_count(1, timeout=20000)
        heads = table.locator("thead th").all_inner_texts()
        assert heads[1:] == ["名称", "规格型号", "生产厂家", "数量"], heads             # first-seen column order
        rows = table.locator("tbody tr")
        expect(rows).to_have_count(2)
        assert rows.nth(1).locator("td").nth(2).inner_text().strip() == ""           # the dropped cell stays blank
        assert "3" in rows.nth(1).locator("td").nth(3).inner_text()                   # and 数量 keeps its column
        assert "总计" not in table.locator("tbody").inner_text()                     # a total after the table is not a row
        expect(table.locator("tfoot")).to_contain_text("总计")                       # it closes the table
        assert table.locator("tbody th .pf-cell-mark").count() == 0                   # a row label is a header, no state mark
        expect(rows.nth(1).locator("th button[data-cell]")).to_have_count(1)         # but its passage stays selectable
        assert "num" in table.locator("thead th").nth(4).get_attribute("class")      # 数量: numbers right-aligned
        expect(page.locator(".pf-legend").first).to_contain_text("已链接" if zh else "Linked")
        forms = page.locator("table[data-passage-form]")
        expect(forms).to_have_count(1)                                                # 合同编号 + 买受人
        assert forms.first.locator("tbody tr").count() == 2
        assert "Some prose before the table." in page.locator(".pf-reading").inner_text()   # prose with a row heading stays a card
        cell = table.locator("button[data-cell]").filter(has_text="FR-2")
        expect(cell).to_have_attribute("data-state", "linked")
        cell.focus()
        page.keyboard.press("Enter")                                                  # keyboard reachable
        detail = page.locator("[data-cell-detail]")
        expect(detail.locator("[data-link]")).to_have_count(1)
        expect(detail).to_contain_text("第2行 · 规格型号")
        expect(detail).to_contain_text("FR-2")
        expect(detail.get_by_role("button", name="编辑" if zh else "Edit")).to_be_visible()
        expect(detail.get_by_label("记录角色" if zh else "Record role")).to_be_visible()
        page.keyboard.press("Escape")                                                 # Escape closes, focus back on the cell
        expect(detail).to_have_count(0)
        expect(cell).to_be_focused()
        if width < 500:
            assert page.evaluate("document.querySelector('[data-passage-table]').parentElement.scrollWidth"
                                 " >= document.querySelector('[data-passage-table]').parentElement.clientWidth")
        overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow, f"horizontal page scroll on Evidence at {width}px"

        page.goto(base + f"#{DS}/model")
        tab = page.get_by_role("button", name="本体" if zh else "Ontology", exact=True)
        expect(tab).to_be_visible(timeout=30000)
        expect(page.get_by_role("button", name="语义模型" if zh else "Semantic model", exact=True)).to_be_visible()
        tab.click()
        canvas = page.locator("[data-ontology]")
        expect(canvas).to_contain_text("本体是给定的输入" if zh else "The ontology is a given input.", timeout=20000)
        page.wait_for_timeout(400)
        zoom = page.evaluate("new DOMMatrix(getComputedStyle(document.querySelector('[data-ontology] .react-flow__viewport')).transform).a")
        assert zoom >= 0.6, zoom                                                      # labels readable without zooming
        if width >= 980:
            assert not half_cards(page), half_cards(page)                             # at rest: no card cut by the edge
        expect(canvas.locator(".react-flow__node").filter(has_text="Product").first).to_be_visible()
        contract = canvas.locator(".react-flow__node").filter(has_text="Contract").first
        expect(contract.locator("[data-unmapped]")).to_have_count(1)
        canvas.locator(".react-flow__node").filter(has_text="ProductModel").first.click()
        product = canvas.locator(".react-flow__node").filter(has_text="Product").filter(has_not_text="ProductModel").first
        product.focus()
        page.keyboard.press("Enter")                                                  # keyboard opens the panel
        side = canvas.locator("[data-ontology-entity]")
        page.wait_for_timeout(700)
        if width >= 980:   # the selection pans so the entity and the types it links to are in view
            assert not half_cards(page, ["Product", "ProductModel"]), half_cards(page)
        expect(side).to_contain_text("number")
        expect(side).to_contain_text("ProductNumber")
        expect(side).to_contain_text("Product has product number ProductNumber")      # the ontology's own sentence first
        overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow, f"horizontal page scroll on Model at {width}px"
        assert not errors, errors
        print(f"Tables and ontology passed at {width}px ({lang}).")


if __name__ == "__main__":
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-tables-onto-")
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
