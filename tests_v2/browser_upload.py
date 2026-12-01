"""Mocked browser check of the uploaded-file page (plan 2026-11-25-v2-upload-contract): process on Sources, run
Pipeline A on the one file, add it to all evidence. English at 1440, 980 and 390 px, and Simplified Chinese.

Starts its own server on a free port with an empty state and no provider key. Every /api/ocr and /api/upload response
is a test double written by the implementer; no provider call can happen.
Run with miniconda python3 (Playwright): `python3 tests_v2/browser_upload.py [screenshot dir]`.
V2_PYTHON names the server Python when this tree has no .venv-v2.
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

from browser_form_rows import free_port

ROOT = Path(__file__).resolve().parents[1]
DS = "financial-services"
UP = "ab" * 32
SRC = f"{DS}:source:local-{UP}"
TITLE = "<img src=x onerror=window.hacked=1>letter.pdf"
TEXT = "Facility letter for customer CUST00004, segment CBK. <script>window.hacked=1</script>"
PASSAGES = [{"chunkId": "c1", "page": 0, "text": TEXT}, {"chunkId": "c2", "page": 1, "text": "Repayments are due monthly."},
            {"chunkId": "c3", "page": None, "text": "Closing words."}]


def link(chunk, definition, **more):
    return {"source_id": SRC, "source_revision": UP, "chunk_id": chunk, "definition_id": definition, "canonical_definition_id": None,
            "relation": "states_value_of" if definition else "none", "stated_value": None, "unit": None, "period": None,
            "entity_key": "unresolved", "entity_keys": [], "candidates": [], "scores": {}, "method": "llm", "status": "proposed",
            "notes": {}, "span": {"start": 0, "end": 5, "text": "x"}, **more}


def links(definition):
    gone = [{"definition_id": definition, "rule": "guard:zh_value_not_held", "detail": "x"},
            {"definition_id": definition, "rule": "document_context", "detail": "y"}]
    flag = [{"rule": "label_match", "detail": "d"}, {"rule": "verify", "answer": "no", "detail": "the amount reads as a total"}]
    return [link("c1", definition, notes={"withdrawn": gone}, stated_value="CBK", unit="code", identityKeys=["Customers.CustomerID=CUST00004"],
                 entity_keys=[{"key": "Customers.CustomerID=CUST00004", "how": "stated"},
                              {"key": "Customers.PrimaryRMID=RM7", "how": "derived"}, {"key": "Customers.Nationality=SG", "how": "inherited"}]),
            link("c2", definition, relation="is_about", notes={"flag": flag}), link("c3", None, status="degraded")]


class Mock:
    def __init__(self, page):
        self.state, self.gets, self.posts, self.links, self.error, self.missing, self.add_fails = "staged", 0, [], [], None, False, False
        self.definition = None
        page.route("**/api/ocr", self.ocr)
        page.route("**/api/upload?*", self.get)
        page.route("**/api/upload/*", self.post)
        page.route("**/api/workspace", self.workspace)
        page.route("**/api/evidence-links/export?*", lambda r: r.fulfill(content_type="application/x-ndjson", body="".join(
            json.dumps(k) + "\n" for k in (self.links if self.state == "added" else []))))
        page.route("**/api/mapped-evidence?*", lambda r: r.fulfill(json={"evidence": None}))

    def ocr(self, route):
        if route.request.method == "GET":
            return route.fulfill(json={"available": True, "model": "mistral-ocr-latest"})
        route.fulfill(json={"status": "completed", "provider": "mistral", "model": "mistral-ocr-latest", "uploadId": UP,
                            "source": {"id": SRC, "filename": TITLE}, "pages": [{"index": 0, "markdown": TEXT}], "evidenceStatus": "ephemeral",
                            "evidence": {"sourceId": SRC, "mappings": [], "observations": [
                                {"id": f"{DS}:observation:old", "sourceId": SRC, "title": "Old mapper", "quote": "old", "citation": {"page": 1}}]}})

    def get(self, route):
        self.gets += 1
        assert f"dataset={DS}&id={UP}" in route.request.url, route.request.url
        if self.missing:
            return route.fulfill(status=404, json={"error": "The upload is unavailable."})
        done = self.state in ("linked", "added")
        route.fulfill(json={"uploadId": UP, "state": self.state, "done": 1 if self.state == "running" else 3 * done, "total": 3, "error": self.error,
                            "source": {"id": SRC, "title": TITLE, "mimeType": "application/pdf", "sha256": UP},
                            "passages": PASSAGES if done else [], "links": self.links if done else [], "degraded": 1 if done and self.links else 0})

    def post(self, route):
        action, body = route.request.url.rsplit("/", 1)[1], route.request.post_data_json
        self.posts.append((action, body))
        if action == "link":
            self.state, self.error = "running", None
            return route.fulfill(status=202, json={"state": "running"})
        if self.add_fails:
            self.add_fails = False
            return route.fulfill(status=503, json={"error": "Private PostgreSQL access is unavailable"})
        self.state = "added"
        route.fulfill(json={"sourceId": SRC, "passages": 3, "links": len(self.links), "already": False,
                            "openToRestricted": body.get("openToRestricted") is True})   # the server states the stored choice

    def workspace(self, route):
        response = route.fetch()
        body = response.json()
        data = next(item for item in body["datasets"] if item["id"] == DS)
        self.definition = next(f["id"] for f in data["knowledge"]["structured"]["fields"] if f["name"] == "Customers/CustomerSegment")
        if self.state == "added":
            data["sources"].append({"id": SRC, "title": TITLE, "kind": "pdf", "status": "local_source", "access": "available",
                                    "description": "Uploaded file", "citation": {"locator": "upload"}, "examples": []})
        route.fulfill(json=body)


def no_overflow(page, width):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"horizontal scroll at {width}px"


def english(browser, base, width, shots):
    errors = []
    page = browser.new_page(viewport={"width": width, "height": 930})
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script("localStorage.setItem('v2.lang','en')")
    mock = Mock(page)
    url = base + f"#{DS}/knowledge/upload/{UP}"
    button = lambda name: page.get_by_role("button", name=name, exact=True)

    # Sources: the provider notice, then one link to the page for this file; no old mapper result.
    page.goto(base + f"#{DS}/ingest")
    page.locator("#workspace-file").set_input_files({"name": "letter.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"})
    expect(page.locator(".file-library-upload")).to_contain_text("sent to the configured model provider")
    page.locator(".file-added .file-open").click()
    expect(page.locator("#ingest-inspector")).to_contain_text("sent to the configured model provider")
    button("Run OCR").click()
    button("Send to Mistral").click()
    go = page.get_by_role("link", name="Link to the model", exact=True)
    expect(go).to_have_attribute("href", f"#{DS}/knowledge/upload/{UP}")
    expect(go).to_have_class(re.compile("primary"))
    expect(page.locator(".result-mapping")).to_have_count(0)
    no_overflow(page, width)
    go.click()

    # The page: this file only.
    expect(page.get_by_role("heading", level=1)).to_have_text("Link to the model")
    expect(page.locator("#pf-root")).to_contain_text(TITLE)
    expect(page.get_by_role("link", name="Back to Sources")).to_have_attribute("href", f"#{DS}/ingest")
    expect(page.locator("#graph-canvas, #graph-filters, #knowledge-workspace-tools")).to_have_count(0)
    expect(page.locator('#rail [aria-current="step"]')).to_have_attribute("data-step", "ingest")
    expect(page.locator("#top")).not_to_contain_text("Knowledge")
    expect(page.locator("#pf-root")).to_contain_text("sent to the configured model provider")
    expect(button("Add to all evidence")).to_be_disabled()
    assert not mock.posts
    mock.links = links(mock.definition)
    button("Run Pipeline A").click()

    # Progress, polled; polling stops on leave.
    bar = page.get_by_role("progressbar")
    expect(bar).to_have_attribute("value", "1")
    expect(page.locator("#pf-root")).to_contain_text("1 of 3")
    expect(button("Add to all evidence")).to_be_disabled()
    assert page.evaluate("document.activeElement.closest('#pf-root') !== null"), "focus was lost"
    assert mock.posts == [("link", {"dataset": DS, "uploadId": UP})], mock.posts
    page.goto(base + f"#{DS}/ingest")
    page.wait_for_timeout(300)
    seen = mock.gets
    page.wait_for_timeout(2500)
    assert mock.gets == seen, "polling went on after leaving"

    # Failed, retry.
    mock.state, mock.error = "failed", "The labelling model could not be reached."
    page.goto(url)
    expect(page.get_by_role("alert")).to_contain_text("could not be reached")
    expect(button("Add to all evidence")).to_be_disabled()
    button("Try again").click()
    expect(bar).to_be_visible()
    assert mock.posts[-1] == ("link", {"dataset": DS, "uploadId": UP, "again": True})

    # Linked: the same rows as step 3 Evidence.
    mock.state = "linked"
    expect(page.locator(".pf-reading .pf-row")).to_have_count(3)
    first = page.locator(".pf-row").first
    expect(first).to_contain_text(TEXT)
    expect(first.locator(".pf-link")).to_contain_text("Customers ›")
    for text in ("states value", "CBK code", "Customer"):
        expect(first).to_contain_text(text)
    expect(first.locator(".pf-entities em")).to_have_text(["stated", "derived", "inherited"])
    expect(first).to_contain_text("page 1")
    expect(page.locator(".pf-row").nth(1)).to_contain_text("is about")
    expect(page.locator(".pf-row").nth(2)).to_contain_text("No link")
    flagged = page.locator(".pf-row").nth(1)
    expect(flagged.locator(".pf-tag.amber")).to_have_text("Needs a closer look")
    expect(flagged).to_contain_text("Found by the field label, not by the first reading")
    expect(flagged).to_contain_text("The second check did not confirm this link: the amount reads as a total")
    expect(first.locator(".pf-withdrawn")).to_have_count(2)
    expect(first.locator(".pf-withdrawn").first).to_contain_text("Removed by a rule: Customers › Customer segment (the value is not one the field holds)")
    expect(first.locator(".pf-withdrawn").nth(1)).to_contain_text("another business side than the document's records")
    expect(first.locator(".pf-tag.amber")).to_have_count(0)
    assert page.evaluate("""() => [...document.querySelectorAll('.pf-row, .pf-link, .pf-flag, .pf-withdrawn, .pf-passage')]
        .filter(n => n.scrollWidth > n.clientWidth + 1).length""") == 0, "a row or note overflows its box"
    expect(page.locator(".pf-row button")).to_have_count(0)        # links are reviewed on step 3, after the add
    expect(page.locator(".pf-kpis div")).to_have_text([re.compile(r"Passages\s*3"), re.compile(r"Linked\s*2"),
                                                      re.compile(r"No link\s*1"), re.compile(r"Degraded\s*1")])
    assert page.evaluate("!window.hacked") and page.locator("#pf-root script, #pf-root img").count() == 0
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/upload-linked-{width}.png", full_page=True)

    # Add: one inline confirmation; Cancel writes nothing.
    button("Add to all evidence").click()
    ask = page.get_by_role("group", name="Confirm add to all evidence")
    expect(ask).to_contain_text("are saved to this dataset")
    expect(ask).to_contain_text("proposals until a person approves them")
    box = ask.get_by_label("Restricted readers can view this file")           # UR-A8: off by default, label clickable
    expect(box).not_to_be_checked()
    expect(ask).to_contain_text("Identifiers stay masked")
    expect(ask).to_contain_text("remove the file and add it again")
    expect(ask).to_be_focused()
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/upload-confirm-{width}.png", full_page=True)
    ask.get_by_role("button", name="Cancel").click()
    expect(ask).to_have_count(0)
    expect(button("Add to all evidence")).to_be_focused()
    assert mock.posts[-1][0] == "link"
    mock.add_fails = True
    button("Add to all evidence").click()
    button("Confirm and add").click()
    expect(page.get_by_role("alert")).to_contain_text("PostgreSQL")
    button("Confirm and add").click()
    expect(page.locator(".pf-ok")).to_contain_text("Added to all evidence")
    expect(page.locator(".pf-ok")).to_be_focused()
    assert mock.posts[-1] == ("add", {"dataset": DS, "uploadId": UP})           # unticked: the field is not sent
    expect(page.locator("#pf-root")).to_contain_text("Restricted readers cannot view this file.")
    expect(button("Add to all evidence")).to_have_count(0)
    page.screenshot(path=f"{shots}/upload-added-{width}.png", full_page=True)
    page.goto(base + f"#{DS}/ingest")                               # a normal source now, listed once
    row = page.locator(f'[data-file-row="local-{UP}"]')
    expect(row).to_contain_text(TITLE)
    expect(page.locator("[data-file-row]").filter(has_text="letter.pdf")).to_have_count(1)
    page.goto(url)                                                   # already added
    page.get_by_role("link", name="Open in Evidence").click()
    expect(page).to_have_url(re.compile(rf"#{DS}/evidence/local-{UP}$"))
    expect(page.locator(".pf-toolbar select").first).to_have_value(SRC)

    # Zero links: adding stays allowed.
    mock.state, mock.links = "linked", []
    page.goto(url)
    expect(page.locator("#pf-root")).to_contain_text("No passage links to the model.")
    expect(button("Add to all evidence")).to_be_enabled()
    button("Add to all evidence").click()                                          # UR-A8: tick, add, the choice is shown
    box = page.get_by_label("Restricted readers can view this file")
    page.get_by_text("Restricted readers can view this file", exact=True).click()
    expect(box).to_be_checked()
    box.focus()
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/upload-open-{width}.png", full_page=True)
    button("Confirm and add").click()
    expect(page.locator(".pf-ok")).to_contain_text("Added to all evidence")
    assert mock.posts[-1] == ("add", {"dataset": DS, "uploadId": UP, "openToRestricted": True}), mock.posts[-1]
    expect(page.locator("#pf-root")).to_contain_text("Restricted readers can view this file.")
    mock.state = "linked"
    # Not found or expired.
    mock.missing = True
    page.reload()
    expect(page.locator("#pf-root")).to_contain_text("Process the file again")
    expect(button("Run Pipeline A")).to_have_count(0)
    expect(button("Add to all evidence")).to_have_count(0)
    # The other users of the knowledge route keep their page.
    page.goto(base + f"#{DS}/knowledge")
    expect(page.get_by_role("heading", name="Evidence-to-definition mappings")).to_be_visible()
    assert not errors, errors
    page.close()


def reader(browser, base):
    page = browser.new_page()
    page.add_init_script("localStorage.setItem('v2.lang','en')")
    mock = Mock(page)
    page.route("**/api/session", lambda r: r.fulfill(json=(lambda b: {**b, "principal": {**b["principal"], "role": "reader"}})(r.fetch().json())))
    page.goto(base + f"#{DS}/knowledge/upload/{UP}")
    expect(page.locator("#pf-root")).to_contain_text("Only an admin")
    expect(page.locator("#pf-root button")).to_have_count(0)
    assert not mock.gets
    page.close()


AUDIO_RESULT = {"status": "completed", "provider": "mistral", "model": "voxtral-mini-latest", "uploadId": UP,
                "source": {"id": SRC, "filename": "talk.mp3", "mimeType": "audio/mpeg"}, "evidenceStatus": "ephemeral",
                "pages": [{"index": 0, "markdown": "Hello, this is the buyer.\nThe seller confirms delivery."}],
                "evidence": {"sourceId": SRC, "mappings": [], "observations": [
                    {"id": f"{DS}:observation:a{n}", "sourceId": SRC, "quote": quote, "title": "Transcript",
                     "citation": {"kind": "transcript", "startLine": n, "startSeconds": 2.0 * n, "endSeconds": 2.0 * n + 2,
                                  "speaker": speaker}}
                    for n, (speaker, quote) in enumerate([("speaker_1", "Hello, this is the buyer."),
                                                          ("speaker_2", "The seller confirms delivery.")], 1)]}}
TEMPORARY = "Mistral transcription had a temporary problem. Try again."


def local_audio(browser, base, width, shots, lang="en"):
    """AU-A1, AU-A3: an audio file added on Sources gets Transcribe, the same action as dataset audio. It is sent as an
    upload; the result links to the upload page; a provider failure says "try again", the file stays and a retry works.
    Video added here stays unsupported with a truthful reason."""
    zh = lang == "zh-CN"
    say = (lambda en, cn: cn if zh else en)
    page = browser.new_page(viewport={"width": width, "height": 930})
    page.add_init_script(f"localStorage.setItem('v2.lang','{lang}')")
    held, sent = [], []

    def ocr(route):
        if route.request.method == "GET":
            return route.fulfill(json={"available": True, "model": "mistral-ocr-latest",
                                       "transcription": {"available": True, "model": "voxtral-mini-latest"}})
        sent.append(route.request.post_data_json)
        held.append(route)              # answered by the test, so the running state can be seen

    def answer(**reply):
        for _ in range(100):            # the browser reads the file before it posts
            if held:
                return held.pop().fulfill(**reply)
            page.wait_for_timeout(50)
        raise AssertionError("no transcription request was sent")

    page.route("**/api/ocr", ocr)
    page.goto(base + f"#{DS}/ingest")
    page.locator("#workspace-file").set_input_files({"name": "talk.mp3", "mimeType": "audio/mpeg", "buffer": b"ID3" + bytes(64)})
    page.locator(".file-added .file-open").click()
    inspector = page.locator("#ingest-inspector")
    run = inspector.locator('[data-action="ingest-run"]')
    expect(run).to_have_text(say("Transcribe", "转写"))
    expect(run).to_be_enabled()
    expect(inspector.locator(".ingest-processing .helper")).to_have_text(say(
        "Transcribing sends this file to the configured model provider. Audio added here: MP3, M4A, WAV or OGG, up to 12 MiB.",
        "转写时，此文件会发送到已配置的模型提供方。在此添加的音频：MP3、M4A、WAV 或 OGG，不超过 12 MiB。"))
    page.locator("#ingest-inspector [data-ingest-options] summary").click()     # the processor line names the connector
    expect(inspector.locator(".ingest-option strong").first).to_have_text("voxtral-mini-latest")
    expect(inspector.locator('[data-setting="response"], [data-setting="prompt"]')).to_have_count(0)   # not sent: no options
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/audio-{lang}-{width}-1-before.png", full_page=True)

    # failure: the "try again" message; the file stays; Transcribe works again
    run.click()
    page.get_by_role("button", name=say("Send to Mistral", "发送给 Mistral"), exact=True).click()
    expect(inspector.locator("[data-ingest-progress]")).to_contain_text(say(
        "Send the file to the configured model provider and read its text.", "模型提供方"))
    expect(run).to_be_disabled()
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/audio-{lang}-{width}-2-during.png", full_page=True)
    answer(status=502, json={"error": TEMPORARY})
    assert len(sent) == 1 and set(sent[0]) == {"dataset", "mode", "file"} and sent[0]["mode"] == "ocr"
    assert sent[0]["file"]["name"] == "talk.mp3" and sent[0]["file"]["mimeType"] == "audio/mpeg"
    expect(inspector.locator(".workspace-error[role=alert]")).to_have_text(say(TEMPORARY, "Mistral 转写出现临时问题。请重试。"))
    expect(inspector.locator('[data-ingest-tab="configure"]')).to_be_enabled()   # the file stays open; retry below
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/audio-{lang}-{width}-4-failure.png", full_page=True)

    # retry: the transcript by speaker and the next step of an upload
    inspector.locator('[data-ingest-tab="configure"]').click()
    inspector.locator('[data-action="ingest-run"]').click()
    page.get_by_role("button", name=say("Send to Mistral", "发送给 Mistral"), exact=True).click()
    expect(inspector.locator("[data-ingest-progress]")).to_have_count(1)
    answer(json=AUDIO_RESULT)
    go = page.get_by_role("link", name=say("Link to the model", "链接到模型"), exact=True)
    expect(go).to_have_attribute("href", f"#{DS}/knowledge/upload/{UP}")
    expect(inspector.locator(".speaker-transcript li")).to_have_count(2)
    expect(inspector.locator(".speaker-transcript")).to_contain_text("The seller confirms delivery.")
    expect(inspector.locator(".result-mapping")).to_have_count(0)
    assert len(sent) == 2
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/audio-{lang}-{width}-3-after.png", full_page=True)

    # video added here: no action, a truthful reason
    page.goto(base + f"#{DS}/ingest")
    page.locator("#workspace-file").set_input_files({"name": "clip.mp4", "mimeType": "video/mp4", "buffer": bytes(64)})
    page.locator(".file-added .file-open").last.click()
    expect(inspector.locator(".ingest-processing .helper")).to_have_text(say(
        "Video added here cannot be transcribed. Add its audio as an MP3, M4A, WAV or OGG file.",
        "在此添加的视频不能转写。请将其音频添加为 MP3、M4A、WAV 或 OGG 文件。"))
    expect(inspector.locator('[data-action="ingest-run"]')).to_be_disabled()
    no_overflow(page, width)

    # review I2: audio added here that is too large or in another format says so, not "connector unavailable"
    cases = [({"name": "long.mp3", "mimeType": "audio/mpeg", "buffer": b"ID3" + bytes(12 * 1024 * 1024)},
              say("Not available: larger than 12 MiB", "不可用：超过 12 MiB"),
              say("This file is larger than 12 MiB, the limit for audio added here. It can be played but not processed.",
                  "此文件超过 12 MiB，即在此添加的音频的上限。它可以播放，但不能处理。"), "5-oversized"),
             ({"name": "call.flac", "mimeType": "audio/flac", "buffer": b"fLaC" + bytes(64)},
              say("Not available for this audio format", "不支持此音频格式"),
              say("Audio added here can be transcribed as MP3, M4A, WAV or OGG. This format can be played but not processed.",
                  "在此添加的音频须为 MP3、M4A、WAV 或 OGG 才能转写。此格式可以播放，但不能处理。"), "6-format")]
    for file, line, helper, shot in cases:
        page.goto(base + f"#{DS}/ingest")
        page.locator("#workspace-file").set_input_files(file)
        page.locator(".file-added").filter(has_text=file["name"]).locator(".file-open").click()
        page.locator("#ingest-inspector [data-ingest-options] summary").click()
        expect(inspector.locator(".ingest-option strong").first).to_have_text(line)
        expect(inspector.locator(".ingest-processing .helper")).to_have_text(helper)
        expect(inspector.locator('[data-action="ingest-run"]')).to_be_disabled()
        no_overflow(page, width)
        page.screenshot(path=f"{shots}/audio-{lang}-{width}-{shot}.png", full_page=True)
    assert len(sent) == 2
    page.close()


def chinese(browser, base, shots, width=1440):
    page = browser.new_page(viewport={"width": width, "height": 930})
    page.add_init_script("localStorage.setItem('v2.lang','zh-CN')")
    mock = Mock(page)
    page.goto(base + f"#{DS}/ingest")
    expect(page.locator(".file-library-upload")).to_contain_text("模型提供方")
    mock.links = links(mock.definition)
    page.goto(base + f"#{DS}/knowledge/upload/{UP}")
    expect(page.get_by_role("heading", level=1)).to_have_text("链接到模型")
    expect(page.get_by_role("button", name="加入全部证据")).to_be_disabled()
    page.get_by_role("button", name="运行 Pipeline A").click()
    mock.state = "linked"
    expect(page.locator(".pf-row")).to_have_count(3)
    for text in ("陈述值", "涉及", "已陈述", "推导", "继承", "需要再看一眼", "由字段标签找到，而非首次阅读所得",
                 "第二次检查未确认此链接：", "已被规则移除：", "该值不是此字段可取的值", "与文档记录的业务方不同"):
        expect(page.locator(".pf-reading")).to_contain_text(text)
    assert page.evaluate("""() => [...document.querySelectorAll('.pf-row, .pf-link, .pf-flag, .pf-withdrawn, .pf-passage')]
        .filter(n => n.scrollWidth > n.clientWidth + 1).length""") == 0, "a row or note overflows its box"
    page.screenshot(path=f"{shots}/upload-zh-flag.png", full_page=True)
    page.get_by_role("button", name="加入全部证据").click()
    expect(page.locator(".pf-confirm")).to_contain_text("批准")
    page.screenshot(path=f"{shots}/upload-zh.png")
    visible = page.locator(".pf-toolbar, .pf-kpis, .pf-confirm").all_inner_texts()
    left = re.findall(r"[A-Za-z]+ [a-z]+", " ".join(visible).replace(TITLE, "").replace("Pipeline A", ""))
    assert not left, left
    expect(page.locator(".pf-confirm")).to_contain_text("标识符仍会被遮盖")
    page.get_by_label("受限读者可以查看此文件").check()
    no_overflow(page, width)
    page.screenshot(path=f"{shots}/upload-zh-open-{width}.png")
    page.get_by_role("button", name="确认并加入").click()
    expect(page.locator(".pf-ok")).to_contain_text("已加入全部证据")
    expect(page.locator("#pf-root")).to_contain_text("受限读者可以查看此文件。")
    assert mock.posts[-1] == ("add", {"dataset": DS, "uploadId": UP, "openToRestricted": True}), mock.posts[-1]
    page.close()


if __name__ == "__main__":
    shots = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="v2-upload-shots-")
    port, state = free_port(), tempfile.mkdtemp(prefix="v2-upload-")
    env = {k: v for k, v in os.environ.items() if k not in ("MISTRAL_API_KEY", "V2_ICEBERG_SETTINGS_DIR", "CDE_TOKEN")}
    assert env.get("V2_PG_BIN"), "set V2_PG_BIN to the PostgreSQL bin folder"
    process = subprocess.Popen([env.get("V2_PYTHON", str(ROOT / ".venv-v2/bin/python")), "-B", "-m", "semantic_pipeline_v2.workspace_server",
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
        with sync_playwright() as playwright, playwright.chromium.launch() as browser:
            for width in (1440, 980, 390):
                english(browser, url, width, shots)
                local_audio(browser, url, width, shots)
                print(f"Upload page passed at {width}px.")
            reader(browser, url)
            chinese(browser, url, shots)
            chinese(browser, url, shots, 390)
            local_audio(browser, url, 980, shots, "zh-CN")
            print("Reader and Simplified Chinese passed.")
    finally:
        process.terminate()
        process.wait(timeout=60)
        shutil.rmtree(state, ignore_errors=True)
