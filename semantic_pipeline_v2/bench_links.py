"""Pipeline A accuracy benchmark: N fresh runs over the labelled passages. Only imports the pipeline.

    MISTRAL_API_KEY=... .venv-v2/bin/python -B semantic_pipeline_v2/bench_links.py run --out DIR --tree TREE \
        --config NAME --part dev|heldout --runs 5 [--env K=V ...]
    .venv-v2/bin/python -B semantic_pipeline_v2/bench_links.py counts
    .venv-v2/bin/python -B semantic_pipeline_v2/bench_links.py table --out DIR --part dev CONFIG [CONFIG ...]

Every run has an empty reply cache (each reply is a fresh live call) and the same recorded embeddings, so retrieval is
fixed and only the model varies. A finished run is skipped. The answer keys are read in memory for scoring: stored
lines hold predictions and right/wrong flags, and nothing that is printed or stored holds an expected target.
"""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import time

MAIN = Path(__file__).resolve().parents[1]
PACKS = MAIN / "qualification/search-verification-2026-11-21"
GOLD = {"A2": MAIN / "tests_v2/fixtures/gold/pathA2_gold.jsonl", "A3": MAIN / "tests_v2/fixtures/gold/pathA3_gold.jsonl",
        "packF": PACKS / "pack_finance_gold.jsonl", "packM": PACKS / "pack_manufacturing_gold.jsonl"}
EMBEDDINGS = [MAIN / "tests_v2/fixtures/embeddings", MAIN / "qualification/outputA-v4-2026-11-22/emb_v4",
              MAIN / "qualification/outputA-v4-2026-11-22/emb_x5"]


def part_of(name, source):
    """The split, fixed before tuning: A2 development, A3 held-out, each pack by a hash of the source document, so
    sentences of one document never sit on both sides."""
    if name in ("A2", "A3"):
        return {"A2": "dev", "A3": "heldout"}[name]
    return "dev" if hashlib.sha256(f"{name}:{source}".encode()).digest()[0] % 2 == 0 else "heldout"


def load_rows(part):
    rows = []
    for name, path in GOLD.items():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
            if line.strip() and not line.startswith("#"):
                row = json.loads(line)
                if part_of(name, row["source"]) == part:
                    rows.append({**row, "_set": name, "_key": f"{name}:{n}"})
    return rows


class Retry:
    """Repeats a call after a provider failure. An unusable reply is the pipeline's business and is kept."""

    def __init__(self, live, tries=6):
        self.live, self.tries, self.model, self.available, self.failures = live, tries, live.model, live.available, 0

    def with_model(self, model):
        return Retry(self.live.with_model(model), self.tries)  # its retries are not in the count of the first client

    def complete(self, system, user, **options):
        from semantic_pipeline_v2.interpreter import ChatError
        for n in range(self.tries):
            try:
                return self.live.complete(system, user, **options)
            except ChatError:
                if n == self.tries - 1:   # not a ChatError: the pipeline must not turn it into an abstention; the run fails
                    raise RuntimeError("not_run: the provider kept failing") from None
                self.failures += 1
                time.sleep(3 * (n + 1))


def run(a):
    os.environ["V2_INTERPRET_WORKERS"] = a.workers
    os.environ.update(kv.split("=", 1) for kv in a.env)
    sys.path.insert(0, a.tree)
    from semantic_pipeline_v2 import evaluate_mapping as em
    from semantic_pipeline_v2.chunk_index import MistralEmbedder
    from semantic_pipeline_v2.embedding_cache import CachedEmbedder, EmbeddingCache
    from semantic_pipeline_v2.evidence_links import EntityKeys, interpret_items
    from semantic_pipeline_v2.interpreter import CachedChat, ChatCache, Interpreter, MistralChat
    from semantic_pipeline_v2.path1 import Path1Mapper
    from semantic_pipeline_v2.workspace import load_workspace

    print("pipeline:", Path(em.__file__).parent)
    key, root = os.environ["MISTRAL_API_KEY"].strip(), Path(a.out)
    cache = EmbeddingCache(root / "emb")
    if not len(cache):
        for source in EMBEDDINGS:
            cache._rows.update(EmbeddingCache(source)._rows)
    cache.root = root / "emb-more" / a.config   # new vectors are kept apart: two processes never write one file
    embedder = CachedEmbedder(cache, MistralEmbedder(key))
    rows = load_rows(a.part)
    for n in range(1, a.runs + 1):
        out = root / "runs" / a.config / a.part / f"run{n}"
        if (out / "lines.json").exists():
            continue
        started, lines = time.time(), []
        replies, live = ChatCache(out / "chat"), Retry(MistralChat(key, a.model))
        if a.replay:   # the same run of another configuration: shared prompts use the same replies, new ones go live
            replies._rows.update(ChatCache(root / "runs" / a.replay / a.part / f"run{n}" / "chat")._rows)
            if not replies._rows:
                print(f"warning: --replay {a.replay} has no recorded replies for run{n}; every call will go live", file=sys.stderr)
        chat = CachedChat(replies, live, a.model)
        interpreter = Interpreter(chat, a.model)
        try:
            for dataset in sorted({r["dataset"] for r in rows}):
                workspace = load_workspace(dataset)
                mapper, keys = Path1Mapper(workspace, embedder, arm="hybrid_context", strict=True), EntityKeys(workspace)
                chosen = [r for r in rows if r["dataset"] == dataset]
                items = [{"text": r["passage"], "context": r.get("context", ""), "source_kind": r.get("source_kind")}
                         for r in chosen]
                if os.environ.get("V2_DOC_CONTEXT"):   # a gold document is its labelled passages
                    from semantic_pipeline_v2.link_measures import add_document
                    for source in {r["source"] for r in chosen}:
                        add_document([i for i, r in zip(items, chosen) if r["source"] == source], keys)
                decided = interpret_items(mapper, interpreter, keys, items, strict=True, degrade_bad_replies=True)
                lines += [{**flags(r, em._prediction(d), keys, em), "verify": [x["notes"].get("verify") for x in d if x["definition_id"]]}
                          for r, d in zip(chosen, decided)]
        finally:  # every paid reply is kept
            replies.save(model=a.model, prompt_version=interpreter.version)
            cache.save()
        (out / "lines.json").write_text(json.dumps(lines))
        (out / "meta.json").write_text(json.dumps({
            "config": a.config, "part": a.part, "run": n, "model": a.model, "env": a.env, "tree": a.tree,
            "seconds": round(time.time() - started), "calls": interpreter.calls, "replay": a.replay, "retries": live.failures,
            "finished": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1))
        m = score(lines)
        print(f"run{n} {time.time() - started:.0f}s calls={interpreter.calls} retries={live.failures}",
              {k: m[k] for k in ("right", "wrong", "missing", "P", "R", "F1", "false_links", "degraded")}, flush=True)


def flags(r, x, keys, em):
    """Predictions and right/wrong flags of one passage; never the expected target."""
    canonical = {keys.canonical_id(e) for e in r["expected"]}
    values = {k["key"].split("=", 1)[1] for k in x["entity_keys"]}
    entity = None if "entity" not in r else (
        not values if r["entity"] is None else str(r["entity"]).rsplit(":", 1)[-1] in values)
    return {"set": r["_set"], "key": r["_key"], "dataset": r["dataset"], "category": r.get("category"),
            "positive": bool(r["expected"]), "selected": x["selected"], "links": x["all_selected"],
            "relation": x["relation"], "stated_value": x["stated_value"], "degraded": x["degraded"],
            "strict": x["selected"] in r["expected"], "canonical": bool(x["selected"]) and x["canonical"] in canonical,
            "relation_ok": x["relation"] == em.NEW_RELATION.get(r["relation"], r["relation"]),
            "valued": bool(r.get("stated_value")),
            "value_ok": bool(r.get("stated_value")) and em._norm(x["stated_value"] or "") == em._norm(r["stated_value"]),
            "entity_ok": entity, "link_ok": [c in canonical for c in x["all_canonical"]]}


def folder(a):
    """OCR every PDF of a folder, cut and link it as ingest does, and write the links of all files as one JSON list.
    The OCR pages are kept beside the output, so runs after the first read the same text."""
    os.environ["V2_INTERPRET_WORKERS"] = a.workers
    os.environ.update(kv.split("=", 1) for kv in a.env)
    sys.path.insert(0, a.tree)
    from semantic_pipeline_v2.chunk_index import ChunkIndex, MistralEmbedder, units_from_pages
    from semantic_pipeline_v2.embedding_cache import CachedEmbedder, EmbeddingCache
    from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
    from semantic_pipeline_v2.interpreter import Interpreter, MistralChat
    from semantic_pipeline_v2.ocr import MistralOcr
    from semantic_pipeline_v2.path1 import Path1Mapper
    from semantic_pipeline_v2.workspace import load_workspace

    key, root = os.environ["MISTRAL_API_KEY"].strip(), Path(a.out)
    (root / "ocr").mkdir(parents=True, exist_ok=True)
    cache = EmbeddingCache(root / "emb")
    embedder, workspace = CachedEmbedder(cache, MistralEmbedder(key)), load_workspace(a.dataset)
    mapper, keys = Path1Mapper(workspace, embedder, strict=True), EntityKeys(workspace)
    for n in range(1, a.runs + 1):
        links = []
        for pdf in sorted(Path(a.folder).glob("*.pdf")):
            raw, kept = pdf.read_bytes(), root / "ocr" / f"{pdf.stem}.json"
            if not kept.exists():
                kept.write_text(json.dumps(MistralOcr(key).process(pdf.name, "application/pdf", raw, {})["pages"]))
            ident, index = f"{a.dataset}:source:{pdf.stem}", ChunkIndex(root / f"index-run{n}", embedder.space)
            index.ingest(scope=a.dataset, source_id=ident, revision=hashlib.sha256(raw).hexdigest(),
                         units=units_from_pages(json.loads(kept.read_text())), kind="document", embedder=embedder)
            rows = index.read(a.dataset, ident)
            links += build_links(workspace, rows, mapper, Interpreter(Retry(MistralChat(key, a.model)), a.model), keys,
                                 title=a.title or pdf.stem, source_kind=a.kind,
                                 artifact=index.artifact(rows[0]["content_hash"]) if rows else None)
            print(pdf.name, "chunks", len(rows), flush=True)
        cache.save()
        (root / f"links_run{n}.json").write_text(json.dumps(links, ensure_ascii=False))
        print(f"run{n}", "links", sum(bool(k["definition_id"]) for k in links), "degraded",
              sum(k["status"] == "degraded" for k in links), flush=True)


SOURCES = {"call": "cleaned_audio", "form1": "cleaned_pdf_1", "form2": "cleaned_pdf_2", "str3": "cleaned_pdf_3",
           "str4": "cleaned_pdf_4", "str5": "cleaned_pdf_5"}
CHINESE = {f"zh{n}": f"MFG-ZH-0{n}" for n in range(1, 7)}


def sources(a):
    """The unlabelled sources: links of the stored chunks of a (stopped) state copy, N times. Read-only on the state."""
    os.environ["V2_INTERPRET_WORKERS"] = a.workers
    os.environ.update(kv.split("=", 1) for kv in a.env)
    sys.path.insert(0, a.tree)
    from semantic_pipeline_v2.chunk_index import ChunkIndex, MistralEmbedder
    from semantic_pipeline_v2.embedding_cache import CachedEmbedder, EmbeddingCache
    from semantic_pipeline_v2.evidence_links import EntityKeys, build_links
    from semantic_pipeline_v2.interpreter import Interpreter, MistralChat
    from semantic_pipeline_v2.path1 import Path1Mapper
    from semantic_pipeline_v2.workspace import load_workspace

    key, root = os.environ["MISTRAL_API_KEY"].strip(), Path(a.out)
    cache = EmbeddingCache(root / "emb-sources" / a.config)
    embedder = CachedEmbedder(cache, MistralEmbedder(key))
    index = ChunkIndex(Path(a.state) / "mapped-evidence/chunk-index", embedder.space)
    dataset, chosen = ("manufacturing", CHINESE) if a.chinese else ("financial-services", SOURCES)
    workspace = load_workspace(dataset)
    mapper, keys = Path1Mapper(workspace, embedder, strict=True), EntityKeys(workspace)
    for name, short in chosen.items():
        ident = f"{dataset}:source:{short}"
        rows = index.read(dataset, ident)
        record = next(s for s in workspace["sources"] if s["id"] == ident)
        for n in range(1, a.runs + 1):
            out = root / "runs" / a.config / "sources" / f"run{n}" / f"{name}.json"
            if out.exists() or not rows:
                continue
            live = Retry(MistralChat(key, a.model))
            links = build_links(workspace, rows, mapper, Interpreter(live, a.model), keys, title=record.get("title"),
                                source_kind=record.get("kind"), artifact=index.artifact(rows[0]["content_hash"]))
            cache.save()
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(links))
            print(name, n, "chunks", len(rows), "links", sum(bool(k["definition_id"]) for k in links),
                  "degraded", sum(k["status"] == "degraded" for k in links), flush=True)


def prf(right, wrong, missing):
    p = right / (right + wrong) if right + wrong else 0.0
    r = right / (right + missing) if right + missing else 0.0
    return {"P": p, "R": r, "F1": 2 * p * r / (p + r) if p + r else 0.0}


def score(lines):
    """Counts and rates. A wrong link is a selected definition that is not acceptable, on any passage."""
    positive = [x for x in lines if x["positive"]]
    selected = [x for x in lines if x["selected"]]
    out = {"n": len(lines), "n_positive": len(positive), "n_negative": len(lines) - len(positive),
           "abstentions": len(lines) - len(selected),
           "false_links": sum(not x["positive"] for x in selected), "degraded": sum(x["degraded"] for x in lines),
           "links_right": sum(sum(x["link_ok"]) for x in lines), "links_wrong": sum(x["link_ok"].count(False) for x in lines),
           "served": sum(any(x["link_ok"]) for x in positive)}
    for name in ("strict", "canonical"):
        right = sum(x[name] for x in selected)
        row = {"right": right, "wrong": len(selected) - right, "missing": len(positive) - right}
        row |= prf(*row.values())
        out |= row if name == "strict" else {"canonical_" + k: v for k, v in row.items()}
    both = sum(x["strict"] and x["relation_ok"] for x in selected)
    out |= {"relation_" + k: v for k, v in {"right": both, **prf(both, len(selected) - both, len(positive) - both)}.items()}
    valued = [x for x in lines if x["valued"]]
    right, given = sum(x["strict"] and x["value_ok"] for x in valued), sum(x["stated_value"] is not None for x in valued)
    out |= {"value_n": len(valued), "value_right": right, "value_wrong": given - right, "value_missing": len(valued) - given}
    entity = [x for x in lines if x["entity_ok"] is not None]
    return out | {"entity_n": len(entity), "entity_right": sum(x["entity_ok"] for x in entity)}


def stability(runs):
    """Over the runs: share of distinct links (passage, definition) and of right links seen in every run, and share of
    passages whose whole link set is the same in every run."""
    seen, right, sets = Counter(), Counter(), defaultdict(set)
    for lines in runs:
        for x in lines:
            sets[x["key"]].add(tuple(sorted(set(x["links"]))))
            seen.update((x["key"], d) for d in set(x["links"]))
            right.update((x["key"], d) for d, ok in dict(zip(x["links"], x["link_ok"])).items() if ok)
    share = lambda c: sum(v == len(runs) for v in c.values()) / len(c) if c else 0.0  # noqa: E731
    return {"links_in_all": share(seen), "right_in_all": share(right), "distinct_links": len(seen),
            "same_passages": sum(len(s) == 1 for s in sets.values()) / len(sets)}


def table(a):
    for config in a.configs:
        runs = [json.loads(p.read_text()) for p in sorted((Path(a.out) / "runs" / config / a.part).glob("run*/lines.json"))]
        runs = [[x for x in lines if a.set in (None, x["set"])] for lines in runs]
        scores = [score(lines) for lines in runs]
        print(f"== {config} {a.part} {a.set or 'all'} runs={len(runs)}")
        for k in scores[0]:
            v = [s[k] for s in scores]
            print(f"  {k:20s} {statistics.mean(v):.4f} [{min(v):.4f}, {max(v):.4f}]")
        print("  stability", {k: round(v, 4) for k, v in stability(runs).items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("counts")
    live = sub.add_parser("run")
    live.add_argument("--part", choices=("dev", "heldout"), required=True)
    live.add_argument("--replay")
    plain = sub.add_parser("sources")
    plain.add_argument("--chinese", action="store_true", help="the six Chinese contracts (needs V2_ZH_SOURCES=1)")
    files = sub.add_parser("folder")
    files.add_argument("--folder", required=True)
    files.add_argument("--dataset", default="manufacturing")
    files.add_argument("--title", help="document title shown to the model (default: the file name)")
    files.add_argument("--kind", default="synthetic-contract")
    for p in (live, plain, files):
        p.add_argument("--out", required=True)
        p.add_argument("--tree", default=str(MAIN))
        p.add_argument("--config", required=p is not files)
        p.add_argument("--runs", type=int, default=5)
        p.add_argument("--env", nargs="*", default=[])
        p.add_argument("--workers", default="2")
        p.add_argument("--model", help="default: the pinned model; with --replay, the name the recordings used")
    plain.add_argument("--state", default=str(Path.home() / "v2-demo-state-bench"))
    view = sub.add_parser("table")
    view.add_argument("--out", required=True)
    view.add_argument("--part", choices=("dev", "heldout"), required=True)
    view.add_argument("--set", choices=tuple(GOLD))
    view.add_argument("configs", nargs="+")
    a = parser.parse_args()
    if hasattr(a, "model") and not a.model:
        from .interpreter import DEFAULT_MODEL, RECORDED_MODEL
        a.model = RECORDED_MODEL if getattr(a, "replay", None) else DEFAULT_MODEL
    if a.action == "counts":
        for part in ("dev", "heldout"):
            rows = load_rows(part)
            print(part, len(rows), "valued", sum(bool(r.get("stated_value")) for r in rows),
                  "entity", sum("entity" in r for r in rows),
                  dict(sorted(Counter(f"{r['_set']}/{'positive' if r['expected'] else 'abstain'}" for r in rows).items())))
    else:
        {"run": run, "sources": sources, "folder": folder, "table": table}[a.action](a)


if __name__ == "__main__":
    sys.path.pop(0)  # the package directory itself is not an import root
    main()
