"""Live end-to-end storyline of the V2 Semantic Workspace, walked in a real browser as an end user (no mocks).

Steps: 0 open the workspace and pick a dataset; 1 Sources: upload a file and run OCR, or Transcribe for MP3, M4A, WAV or
OGG audio up to 12 MiB (a file the page cannot process, such as a video, stops the run with the page's reason); 2 Model and its
Ontology tab; 3 Evidence: run Pipeline A on the file, add it, read its passages and tables, approve one link and reload;
4 Concepts; 5 Publish (read-only release preview); 6 Ask one question that needs the uploaded file.
Each step prints one PASS or FAIL line with measured facts and saves one screenshot. The run stops at the first FAIL.
Console errors and 4xx/5xx answers on /api/ count as failures. Paid model calls: one upload (OCR or transcription and
Pipeline A) and one Ask per run. Nothing is published and no catalog is built.

Run with the Playwright Python (miniconda):
  python3 tests_v2/browser_storyline.py --base http://host:port --dataset manufacturing --file <pdf|png|jpg|mp3|m4a|wav|ogg> \
      --question "..." --shots <folder> [--lang en|zh-CN]
"""
import argparse
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

DATASETS = {"finance": "financial-services", "financial-services": "financial-services", "manufacturing": "manufacturing"}
SHORT, LONG = 30_000, 600_000          # ms: page renders; provider work (OCR, Pipeline A, Ask)


class StepFailed(Exception):
    pass


class Story:
    def __init__(self, page, args):
        self.pg, self.a, self.step, self.problems = page, args, "0", []
        self.base = args.base.rstrip("/") + "/"
        self.ds = DATASETS[args.dataset]
        self.name = Path(args.file).name
        self.shots = Path(args.shots)
        self.shots.mkdir(parents=True, exist_ok=True)
        self.results = []
        page.on("console", lambda m: m.type == "error" and self.problems.append(f"console: {m.text[:200]} at {m.location.get('url', '?')}"))
        page.on("pageerror", lambda e: self.problems.append(f"page error: {str(e)[:300]}"))
        page.on("response", lambda r: "/api/" in r.url and r.status >= 400 and self.problems.append(r))   # body read at report time
        page.on("requestfailed", lambda r: "/api/" in r.url and "ERR_ABORTED" not in str(r.failure) and self.problems.append(f"request failed {r.method} {r.url}: {r.failure}"))

    def _body(self, response):
        """The server's answer. Reading a failed response's own body hung a run, so a GET is asked again (same cookies)."""
        if response.request.method != "GET":
            return "(body of a failed POST not re-read)"
        try:
            return self.pg.context.request.get(response.url, timeout=15_000).text()[:300]
        except Exception as e:
            return f"(no body: {type(e).__name__})"

    def t(self, text):
        """The UI text in the chosen language, from the app's own dictionary."""
        return self.pg.evaluate("s => window.t ? window.t(s) : s", text)

    def check(self, ok, what):
        if not ok:
            raise StepFailed(what)

    def run(self, step, title, fn):
        self.step, self.problems[:] = step, []
        start = time.time()
        facts, error = "", None
        try:
            facts = fn() or ""
        except StepFailed as e:
            error = str(e)
        except Exception as e:               # a Playwright timeout names the selector that never showed
            lines = str(e).splitlines()
            error = f"{type(e).__name__}: {lines[0][:300]} {' '.join(x.strip() for x in lines if 'waiting for' in x)[:300]}"
        secs = time.time() - start
        shot = self.shots / f"{step}-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}.png"
        try:
            self.pg.screenshot(path=str(shot), full_page=False)
        except Exception:
            pass
        if not error and self.problems:
            error = "console or network errors"
        status = "FAIL" if error else "PASS"
        print(f"{status} step {step} {title} ({secs:.1f} s) :: {facts}{' :: ' + error if error else ''} :: {shot}", flush=True)
        for p in self.problems:
            if not isinstance(p, str):
                p = f"HTTP {p.status} {p.request.method} {p.url.split('/', 3)[-1][:200]}: {self._body(p)}"
            print(f"     {p}", flush=True)
        self.results.append((step, status))
        if error:
            raise SystemExit(1)

    # ------------------------------------------------------------------ steps
    def open_dataset(self):
        pg = self.pg
        pg.goto(self.base + "#datasets")
        card = pg.locator(f'[data-dataset="{self.ds}"]')
        card.wait_for(timeout=SHORT)
        card.locator("a.open-workspace").click()
        pg.locator("nav a[data-step='ingest']").wait_for(timeout=SHORT)
        pg.locator("nav a[data-step='ingest']").click()
        pg.locator("#workspace-file").wait_for(state="attached", timeout=SHORT)
        lang = pg.evaluate("document.documentElement.lang")
        self.check(lang == self.a.lang, f"page language is {lang}, expected {self.a.lang}")
        account = pg.locator('[data-action="account"]').inner_text()
        return f"dataset {self.ds}; account {account}; language {lang}"

    def upload(self):
        pg = self.pg
        pg.locator("#workspace-file").set_input_files(self.a.file)
        row = pg.locator(".file-added").filter(has_text=self.name)
        row.first.wait_for(timeout=SHORT)
        row.first.locator(".file-open").click()
        # the panel settles on an enabled Run OCR or Transcribe button, or on a disabled one with the reason (a video added here)
        pg.wait_for_function("""checking => { const i = document.querySelector('#ingest-inspector');
            const b = i && i.querySelector('[data-action="ingest-run"]'), h = i && i.querySelector('.ingest-processing .helper');
            return b && h && (!b.disabled || h.innerText.trim() !== checking); }""", arg=self.t("Checking the original…"), timeout=SHORT)
        run = pg.locator('#ingest-inspector [data-action="ingest-run"]')
        kind = run.inner_text().strip()
        if run.is_disabled():
            reason = pg.locator("#ingest-inspector .ingest-processing .helper").first.inner_text().strip()
            raise StepFailed(f"{self.name} cannot be processed here; '{kind}' is disabled and the page says: {reason}")
        self.check(kind in (self.t("Run OCR"), self.t("Transcribe")), f"the run button reads '{kind}'")
        run.click()
        pg.get_by_role("button", name=self.t("Send to Mistral"), exact=True).click()
        start = time.time()
        link = pg.get_by_role("link", name=self.t("Link to the model"), exact=True)
        failed = pg.locator("#ingest-inspector [role='alert']")      # a provider error is shown at once: stop there
        link.or_(failed).first.wait_for(timeout=LONG)
        waited = time.time() - start
        if failed.count():
            raise StepFailed(f"'{kind}' failed after {waited:.0f} s; the page says: {failed.first.inner_text().strip()[:300]}")
        text = pg.locator("#ingest-inspector").inner_text()
        self.check(len(text.strip()) > 100, "the extracted text is not shown")
        self.link_href = link.get_attribute("href")
        return f"file {self.name}; '{kind}' finished after {waited:.0f} s; inspector text {len(text)} chars"

    def model(self):
        pg = self.pg
        pg.locator("nav a[data-step='model']").click()
        pg.get_by_role("button", name=self.t("Semantic model"), exact=True).wait_for(timeout=SHORT)
        tables = pg.locator(".react-flow__node[data-id]").count()
        pg.get_by_role("button", name=self.t("Ontology"), exact=True).click()
        onto = pg.locator("[data-ontology]")
        onto.locator(".react-flow__node").first.wait_for(timeout=SHORT)
        nodes = onto.locator(".react-flow__node")
        n = nodes.count()
        pg.wait_for_timeout(500)      # one polling interval: the canvas fits its view after the first paint
        zoom = pg.evaluate("new DOMMatrix(getComputedStyle(document.querySelector('[data-ontology] .react-flow__viewport')).transform).a")
        nodes.first.click()
        side = onto.locator("[data-ontology-entity]")
        side.get_by_role("heading", level=2).wait_for(timeout=SHORT)
        heading = side.get_by_role("heading", level=2).inner_text()
        self.check(heading != self.t("Ontology"), "selecting an entity type did not open its side panel")
        self.check(self.t("Identity") in side.inner_text(), "the entity side panel shows no identity")
        return f"semantic model {tables} table cards; ontology {n} entity types at zoom {zoom:.2f}; side panel '{heading}'"

    def evidence(self):
        pg = self.pg
        pg.goto(self.base + self.link_href)
        start = time.time()
        pg.get_by_role("button", name=self.t("Run Pipeline A"), exact=True).click()
        add = pg.get_by_role("button", name=self.t("Add to all evidence"), exact=True)
        pg.wait_for_function("name => [...document.querySelectorAll('button')].some(b => b.innerText.trim() === name && !b.disabled)",
                             arg=self.t("Add to all evidence"), timeout=LONG)
        linked_secs = time.time() - start
        kpis = dict(zip(pg.locator(".pf-kpis dt").all_inner_texts(), pg.locator(".pf-kpis dd").all_inner_texts()))
        passages = int(kpis.get(self.t("Passages"), "0"))
        self.check(passages > 0, f"Pipeline A finished with no passage: {kpis}")
        add.click()
        pg.get_by_role("button", name=self.t("Confirm and add"), exact=True).click()
        pg.locator(".pf-ok").wait_for(timeout=SHORT)
        pg.get_by_role("link", name=self.t("Open in Evidence"), exact=True).click()
        self.evidence_url = pg.url
        facts = self.read_source()
        self.check(facts["rows"] > 0, "Evidence lists no passage of the uploaded file")
        self.check(facts["rows"] >= passages, f"Pipeline A made {passages} passages; Evidence shows {facts['rows']}")
        table_note = f"no table; {facts['forms']} form list(s)"
        if facts["tables"]:
            cell = pg.locator("table[data-passage-table] button[data-cell]").first
            cell.click()
            detail = pg.locator("[data-cell-detail]")
            detail.wait_for(timeout=SHORT)
            self.check(detail.locator("[data-link]").count() > 0, "a table cell opened no reviewable passage")
            opened = " ".join(detail.locator(".pf-passage p").first.inner_text().split())[:80]
            table_note = f"{facts['tables']} table(s), {facts['cells']} cells; cell '{cell.inner_text()}' opens passage '{opened}'"
            cell.click()          # a second click on the same cell closes its passage
            detail.wait_for(state="detached", timeout=SHORT)
        self.check(facts["links"] > 0, f"no proposed evidence link is shown (chips: {facts['chips']})")
        chunk, target = self.approve_one()
        pg.reload()
        self.read_source()
        card = self.find_card(chunk, target)
        head = card.locator(".pf-link-head").inner_text() if card else ""
        word = next((w for w in self.reviewed() if w in head), None)
        self.check(word, f"after reload the reviewed link on {chunk} shows: {head[:200] or 'not found'}")
        self.chunk = chunk
        return (f"Pipeline A {linked_secs:.0f} s; KPIs {kpis}; Evidence passages {facts['rows']}; sources named {self.name}: {facts['sources']}; links {facts['links']} "
                f"({facts['chips']}); {table_note}; Edit+Save on '{target}' ({chunk}) shows '{word}' after reload")

    def read_source(self):
        pg = self.pg
        source = pg.locator("main select").first
        source.wait_for(timeout=SHORT)
        chosen = source.evaluate("e => e.options[e.selectedIndex].text")
        self.check(self.name in chosen, f"Evidence opened on '{chosen}', not on the uploaded file")
        pg.get_by_role("group", name=self.t("Evidence view")).get_by_role("button", name=self.t("Reading"), exact=True).click()
        pg.locator("main .pf-reading > li").first.wait_for(timeout=SHORT)
        chips = [c.replace("\n", " ") for c in pg.locator(".pf-chips .pf-chip").all_inner_texts()]
        links = sum(int(c.split()[-1]) for c in chips if not c.startswith(self.t("No link")) and c.split()[-1].isdigit())
        # passages a user can open: prose rows plus table and form cells (each cell is one passage)
        return {"rows": pg.locator("main ol.pf-reading > li.pf-row").count() + pg.locator("main button[data-cell]").count(),
                "sources": len([o for o in source.locator("option").all_inner_texts() if o.startswith(self.name + " ")]), "tables": pg.locator("table[data-passage-table]").count(),
                "cells": pg.locator("table[data-passage-table] button[data-cell]").count(),
                "forms": pg.locator("table[data-passage-form]").count(), "links": links, "chips": chips}

    def proposed_cards(self, scope):
        """Link cards that name a field and carry no review status yet."""
        cards = scope.locator("[data-link]")
        statuses = [self.t(s) for s in ("Approved", "Corrected", "Removed", "Degraded", "Not processed")]
        return [cards.nth(i) for i in range(cards.count()) if not cards.nth(i).locator(".pf-target").inner_text().startswith(self.t("No link"))
                and not any(s in cards.nth(i).locator(".pf-link-head").inner_text() for s in statuses)]

    def approve_one(self):
        pg = self.pg
        found, self.cell = self.proposed_cards(pg.locator("main ol.pf-reading")), None
        if not found:   # every link sits in a table or form: open linked cells until one holds a proposed link
            cells = pg.locator("button[data-cell]")
            for i in range(cells.count()):
                if cells.nth(i).get_attribute("data-state") != "linked":
                    continue
                cells.nth(i).click()
                found = self.proposed_cards(pg.locator("[data-cell-detail]"))
                if found:
                    self.cell = i         # the cell's place in the page: the same after a reload
                    break
        self.check(found, "no proposed link to approve")
        card = found[0]
        chunk = card.evaluate("e => e.closest('li.pf-row').id")
        target = card.locator(".pf-target").inner_text()
        # approve this one link with its own Approve button: its tag turns Approved and "Approve all" counts one fewer
        def remaining():
            text = pg.locator("[data-approve-all]").inner_text()
            return int(text.rsplit("·", 1)[1]) if "·" in text else 0
        before = remaining()
        button = card.locator("[data-approve-one]")
        self.check(button.count() == 1, f"no Approve button on the proposed link to '{target}' ({chunk})")
        # this card, not a sibling already approved: the approved cards naming this target in this passage grow by one
        approved = ("([id, target, word]) => [...document.querySelectorAll('#' + CSS.escape(id) + ' [data-link]')]"
                    ".filter(c => c.querySelector('.pf-target')?.innerText === target && c.querySelector('.pf-link-head').innerText.includes(word)).length")
        had = pg.evaluate(approved, [chunk, target, self.t("Approved")])
        button.click()
        pg.wait_for_function(f"args => ({approved})(args) === {had + 1}", arg=[chunk, target, self.t("Approved")], timeout=SHORT)
        pg.wait_for_function("n => { const b = document.querySelector('[data-approve-all]'); const m = b && b.innerText.match(/·\\s*(\\d+)\\s*$/);"
                             " return (m ? Number(m[1]) : 0) === n; }", arg=before - 1, timeout=SHORT)
        self.check(remaining() == before - 1, f"Approve all counted {remaining()} after one approval, expected {before - 1}")
        return chunk, target

    def reviewed(self):
        return [self.t("Approved"), self.t("Corrected")]

    def find_card(self, chunk, target):
        pg = self.pg
        if self.cell is not None:         # a table or form cell: its passage opens on a click
            cell = pg.locator("button[data-cell]").nth(self.cell)
            cell.wait_for(timeout=SHORT)
            cell.click()
        row = pg.locator("#" + chunk)
        row.first.wait_for(timeout=SHORT)
        cards = row.first.locator("[data-link]").filter(has=pg.locator(".pf-target", has_text=target))
        return cards.first if cards.count() else None

    def concepts(self):
        pg = self.pg
        pg.locator("nav a[data-step='concepts']").click()
        pg.wait_for_function("words => { const m = document.querySelector('main'); return m && (m.querySelector('.pf-meta-line, .pf-error')"
                             " || m.innerText.includes(words)); }", arg=self.t("No concept catalog yet"), timeout=SHORT)
        text = pg.locator("main").inner_text()
        self.check("pf-error" not in pg.locator("main").inner_html() or self.t("No concept catalog yet") in text,
                   f"Concepts shows an error: {pg.locator('main .pf-error').first.inner_text() if pg.locator('main .pf-error').count() else ''}")
        meta = pg.locator(".pf-meta-line")
        state = meta.first.inner_text() if meta.count() else ("no catalog yet" if self.t("No concept catalog yet") in text else "?")
        badge = pg.locator("nav a[data-step='concepts'] [data-step-state]")
        return f"{state}; step badge '{badge.first.inner_text() if badge.count() else 'none'}' (catalog not rebuilt: a build is a paid preview)"

    def publish(self):
        pg = self.pg
        pg.locator("nav a[data-step='review']").click()
        pg.get_by_role("button", name=self.t("Preview release"), exact=True).click()
        preview = pg.locator("[data-release-preview]")
        preview.wait_for(timeout=LONG)
        text = preview.inner_text().replace("\n", " ")
        m = re.search(r"(\d+)\s*(?:evidence-link correction|条证据链接更正)", text)   # the counted phrase, English or Chinese
        corrections = int(m.group(1)) if m else None
        self.check(corrections is not None and corrections >= 1,
                   f"the release preview does not count the approved evidence link: {text[:300]}")
        return f"preview: {text[:260]}"

    def ask(self):
        pg = self.pg
        pg.locator("nav a[data-step='ask']").click()
        pg.locator("[data-chat]").wait_for(timeout=SHORT)
        new = pg.get_by_role("button", name=self.t("New chat"), exact=True).locator("visible=true")
        if new.count():
            new.first.click()
        before = pg.locator("[data-answer]").count()
        pg.locator("#pf-question").fill(self.a.question)
        pg.get_by_role("button", name=self.t("Ask"), exact=True).click()
        start = time.time()
        pg.locator("[data-pending-turn]").wait_for(timeout=SHORT)
        pg.wait_for_function("n => !document.querySelector('[data-pending-turn]') && document.querySelectorAll('[data-answer], [data-tool-card]').length > n",
                             arg=before, timeout=LONG)
        secs = time.time() - start
        card = pg.locator("[data-answer], [data-tool-card]").last
        refusal = card.locator("[data-refusal]")
        if refusal.count():
            more = card.get_by_role("button", name=self.t("Show steps"))
            if more.count():
                more.first.click()
            steps = " | ".join(" ".join(x.split()) for x in card.locator("[data-steps] li").all_inner_texts())[:900]
            raise StepFailed(f"no answer after {secs:.0f} s: {refusal.first.inner_text()[:300]} :: steps: {steps}")
        cites = card.locator("[data-citation]")
        sources = [cites.nth(i).locator(".pf-cite-meta span").first.inner_text() for i in range(cites.count())]
        mine = [s for s in sources if Path(self.name).stem in s or self.name in s]
        self.check(mine, f"answer after {secs:.0f} s cites {sources or 'nothing'}, not {self.name}")
        answer = " ".join(card.inner_text().split())[:240]
        return f"answer after {secs:.0f} s; {len(sources)} citation(s), {len(mine)} to the upload; answer: {answer}"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--dataset", required=True, choices=sorted(DATASETS))
    ap.add_argument("--file", required=True)
    ap.add_argument("--question", required=True)
    ap.add_argument("--shots", required=True)
    ap.add_argument("--lang", default="en", choices=["en", "zh-CN"])
    args = ap.parse_args()
    if not Path(args.file).is_file():
        sys.exit(f"no file {args.file}")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx.add_init_script(f"try {{ localStorage.setItem('v2.lang', '{args.lang}'); }} catch (e) {{}}")
        story = Story(ctx.new_page(), args)
        try:
            story.run("0", "open dataset", story.open_dataset)
            story.run("1", "upload and extract", story.upload)
            story.run("2", "model and ontology", story.model)
            story.run("3", "evidence passages and approval", story.evidence)
            story.run("4", "concepts", story.concepts)
            story.run("5", "publish preview", story.publish)
            story.run("6", "ask", story.ask)
        finally:
            browser.close()
    print("PASS all steps", flush=True)


if __name__ == "__main__":
    main()
