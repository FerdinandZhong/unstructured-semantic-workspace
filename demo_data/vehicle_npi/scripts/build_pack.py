"""Build the `vehicle-npi` dataset pack from the Vehicle NPI blueprint (read-only), revision `atlas-v2`.

    python build_pack.py --blueprint DIR --contracts DIR [--out DIR] [--check]

--blueprint: the blueprint checkout (model, ontology, mapping, snapshot, SQLite file, reference study).
--contracts: the folder with ATLAS-ZH-01..07.pdf, registry.json, registry_more.json, links.json and links_more.json.
--out: the pack folder (default: the folder above this script); its semantics/semantics_overlay.yaml is authored, not built. --check rebuilds in memory and compares bytes.
Every input is pinned by SHA-256. links.json and links_more.json are answer keys: copied by file and only hashed, never read.
All data is synthetic except the bundled published study (CC BY 3.0). No network, no model call.
"""

import argparse
import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sqlite3
import sys

import yaml

SNAPSHOT_ID = "snap-9a19c5496139b24c"
SNAPSHOT_SHA = "c9cd65cfb46c04a92d13d80b2b4f67e7c6e94dbaeb33604ddfb1638237f9ccf9"   # data/raw/snapshots/atlas-v2.json
BLUEPRINT_COMMIT = "3bdc733"
KNOWLEDGE = "02_backend/knowledge"
# The ontology and the mapping are pinned to the copies corrected on 15 December 2026 (user decision): the files of blueprint
# commit 3bdc733 break the official schema (ManyToMany, two entity types without identify_by), so the Workspace refused to build
# an ontology. Until the blueprint adopts the correction, a rebuild from that commit stops at these two pins.
PINS = {  # blueprint file -> sha256
    f"{KNOWLEDGE}/npi.ossie.yaml": "61d5c518d6a6e32d1cb128333fad9c49390fc2a79a5dba602f166dbf8173b596",
    f"{KNOWLEDGE}/npi_ontology.yaml": "2e5deab36582c8e860b09e6e60ed21643b3ea6e326dcbbeb866014e98262de0f",
    f"{KNOWLEDGE}/npi_model.mapping.yaml": "e3ca66b4c8e17a6526924d74ced2be2e25a69e82e652b4c55a446cce38b337f8",
}
CONTRACT_PINS = {
    "ATLAS-ZH-01.pdf": "e500bf1ada0ff6dd8e785227e1c2ac9f4797b6197fd5ac83abf5f1705961e414",
    "ATLAS-ZH-02.pdf": "b96fdc197c1ad1d2d41dcec4e82ce6d196e67dbd348486c8b3f2fc942729c5c3",
    "ATLAS-ZH-03.pdf": "8d8c5452b053e6d34af45209624b66beff6484d36b622cebc88bb5c11180a4e6",
    "links.json": "85d97ab2a1ac34bca784d0c9d70d95494273d2a0151246d8b4ec969573badf0f",
    "registry.json": "025d35948d33a6a7ce2430e62e3a0ae3ecbc03172d13f5ed0efeb244f9346ae1",
    # second sample (user decision 11 December 2026): four contracts with terms that have no table counterpart
    "ATLAS-ZH-04.pdf": "c215567cb4ec104a79abac3eb0c4d6f2903ceb57907b12cc0c4300aa96b7f906",
    "ATLAS-ZH-05.pdf": "891e235a803b55fb9716e27d7b4870e8954a57e8e82bf72b7e290c1401648e82",
    "ATLAS-ZH-06.pdf": "2976a7a53df7e74880a315eca38bd0951e3c59aae851bb9d085f15bbdfafdce5",
    "ATLAS-ZH-07.pdf": "9dfba846cb005d9b5ed97513f829aef84df810ad961ddbac5e3cb80c8a679fa5",
    "registry_more.json": "d148d1fe79e7c2064629fd0e9d87f04e7fb532e215f58b7dcfc56c308eecbad5",
    "links_more.json": "7fd4ff623c6add2c1e41254d1e8f6b0edc5534c2a7eb85be2094cfdb2cbe2a10",
}
# model dataset -> where `atlas-v2` rows come from: a snapshot list, the snapshot program, or a SQLite table
FROM_SNAPSHOT = {"requirement": "requirements", "design_spec": "design_specs", "bom_item": "bom_items",
                 "supplier": "suppliers", "test_plan": "test_plans"}
FROM_SQLITE = {"test_result": "test_results", "design_risk_score": "design_risk_scores"}
REFERENCE = "reference_experiment"
SYNTHETIC = "Synthetic: authored demonstration data. Not real engineering, supplier or contract data."


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_pinned(path, expected):
    data = path.read_bytes()
    if sha(data) != expected:
        raise SystemExit(f"checksum mismatch: {path.name}")
    return data


def csv_bytes(columns, rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow(["" if row[c] is None else row[c] for c in columns])
    return out.getvalue().encode("utf-8")


def js(value):
    return (json.dumps(value, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def enrich_module():
    """demo_data/enrich_ossie.py (a script, not a package), loaded by path relative to this file."""
    path = Path(__file__).resolve().parents[2] / "enrich_ossie.py"
    spec = importlib.util.spec_from_file_location("enrich_ossie", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(blueprint, contracts, out):
    """Return {relative path: bytes} for the whole pack. `out` holds the authored overlay (read, never written)."""
    files = {}
    model_bytes = read_pinned(blueprint / KNOWLEDGE / "npi.ossie.yaml", PINS[f"{KNOWLEDGE}/npi.ossie.yaml"])
    files["semantics/vehicle_npi.base.ossie.yaml"] = model_bytes    # byte copy of the blueprint model, never edited
    overlay_bytes = (out / "semantics/semantics_overlay.yaml").read_bytes()
    files["ontology/foundation_additions_vehicle-npi.approved.yaml"] = (    # authored (user-approved); listed for --check
        out / "ontology/foundation_additions_vehicle-npi.approved.yaml").read_bytes()
    files["semantics/semantics_overlay.yaml"] = overlay_bytes     # authored here; listed so --check knows it
    enrich = enrich_module()
    live = enrich.enrich(yaml.safe_load(model_bytes), yaml.safe_load(overlay_bytes))
    if enrich.lint(live):
        raise SystemExit("the enriched model fails the project lint: " + "; ".join(enrich.lint(live)[:5]))
    live_bytes = enrich.render(live).encode("utf-8")
    files["semantics/vehicle_npi.ossie.yaml"] = live_bytes           # the workspace model: base plus overlay
    files["semantics/OSSIE_REVIEW.md"] = enrich.review_sheet(live).encode("utf-8")
    # foundation.files() finds the pair by the pack folder name, so the copies carry that name (bytes unchanged)
    for src, dest in (("npi_ontology.yaml", "vehicle_npi_ontology.yaml"),
                      ("npi_model.mapping.yaml", "vehicle_npi_model.mapping.yaml")):
        files[f"ontology/{dest}"] = read_pinned(blueprint / KNOWLEDGE / src, PINS[f"{KNOWLEDGE}/{src}"])
    model = yaml.safe_load(model_bytes)
    columns = {d["name"]: [f["name"] for f in d["fields"]] for d in model["datasets"]}

    snapshot_path = blueprint / "data/raw/snapshots/atlas-v2.json"
    snapshot_bytes = read_pinned(snapshot_path, SNAPSHOT_SHA)
    snapshot = json.loads(snapshot_bytes)
    if snapshot["snapshot_id"] != SNAPSHOT_ID:
        raise SystemExit("unexpected snapshot id")
    files["data/csv/program.csv"] = csv_bytes(columns["program"], [snapshot["program"]])
    for name, key in FROM_SNAPSHOT.items():
        files[f"data/csv/{name}.csv"] = csv_bytes(columns[name], snapshot[key])
    database = sqlite3.connect(f"file:{blueprint / 'data/npi.db'}?mode=ro&immutable=1", uri=True)
    database.row_factory = sqlite3.Row
    for name, table in FROM_SQLITE.items():
        rows = database.execute(f"SELECT * FROM {table} WHERE snapshot_id = ? ORDER BY rowid", (SNAPSHOT_ID,)).fetchall()
        files[f"data/csv/{name}.csv"] = csv_bytes(columns[name], [dict(r) for r in rows])
    database.close()
    reference = blueprint / KNOWLEDGE / "reference_data"
    with (reference / "experiments.csv").open(encoding="utf-8", newline="") as stream:
        files[f"data/csv/{REFERENCE}.csv"] = csv_bytes(columns[REFERENCE], list(csv.DictReader(stream)))
    study = json.loads((reference / "manifest.json").read_bytes())
    inputs = {name: sha(data) for name, data in (
        ("npi.ossie.yaml", model_bytes), ("npi_ontology.yaml", files["ontology/vehicle_npi_ontology.yaml"]),
        ("npi_model.mapping.yaml", files["ontology/vehicle_npi_model.mapping.yaml"]), ("atlas-v2.json", snapshot_bytes),
        ("experiments.csv", (reference / "experiments.csv").read_bytes()),
        ("reference manifest.json", (reference / "manifest.json").read_bytes()))}

    for name in CONTRACT_PINS:
        files[f"documents_zh/{name}"] = ("copy", contracts / name, CONTRACT_PINS[name])

    bindings = [{"definition_id": f"{d['name']}.{f['name']}", "dataset": d["name"], "field": f["name"],
                 "source_table": d["source"], "source_column": f["expression"]["dialects"][0]["expression"],
                 "state": "authored_demo_candidate"} for d in model["datasets"] for f in d["fields"]]
    files["semantics/bindings.json"] = js(bindings)
    files["semantics/preparation.json"] = js({
        "producer": f"authored demo model (Vehicle NPI blueprint {BLUEPRINT_COMMIT})",
        "label": SYNTHETIC, "revision": "atlas-v2", "snapshot_id": SNAPSHOT_ID,
        "model_sha256": sha(live_bytes), "base_model_sha256": sha(model_bytes),
        "overlay_sha256": sha(overlay_bytes), "snapshot_sha256": sha(snapshot_bytes), "inputs": inputs,
        "human_approval": "not_recorded", "helios_generation": "not_run", "embeddings": "not_run", "publication": "not_run",
    })
    files["metadata/source.json"] = js({
        "label": SYNTHETIC, "dataset": "vehicle-npi", "revision": "atlas-v2", "snapshot_id": SNAPSHOT_ID,
        "provenance": f"Vehicle NPI blueprint, commit {BLUEPRINT_COMMIT}: authored Ossie model, ontology and mapping, "
                      "the atlas-v2 snapshot, and two SQLite tables filtered to that snapshot id.",
        "tables": {name: f"data/csv/{name}.csv" for name in columns},
        "contracts": "Seven synthetic Simplified Chinese supplier documents (ATLAS-ZH-01 to 07), built outside the "
                     "Workspace. links.json and links_more.json are answer keys for scoring only.",
        "reference_study": {k: study[k] for k in ("source_id", "title", "doi", "source_url", "license_url", "attribution",
                                                  "chemistry")} | {
            "license": "CC BY 3.0",
            "note": "Real published data from an external LMO cell study (table extraction, not simulated). It does "
                    "not measure Atlas components and is never an Atlas test result."},
    })
    return files


def file_sha(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--blueprint", type=Path, required=True)
    parser.add_argument("--contracts", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--check", action="store_true", help="compare the rebuilt bytes with --out; write nothing")
    args = parser.parse_args(argv)
    files = build(args.blueprint, args.contracts, args.out)
    if args.check:
        stale = [p for p, item in files.items() if not (args.out / p).is_file() or (
                 file_sha(args.out / p) != item[2] if isinstance(item, tuple) else (args.out / p).read_bytes() != item)]
        extra = sorted(p.relative_to(args.out).as_posix() for p in args.out.rglob("*") if p.is_file()
                       and p.relative_to(args.out).as_posix() not in files and p.relative_to(args.out).parts[0] != "scripts"
                       and "__pycache__" not in p.parts)
        stale += [f"{name} (extra)" for name in extra]
        print("CHECK FAILED: " + ", ".join(stale) if stale else f"CHECK PASSED: {len(files)} files identical")
        return 1 if stale else 0
    for path, item in files.items():
        target = args.out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(item, tuple):     # copied by file and only hashed; links.json (the answer key) is never parsed
            if file_sha(item[1]) != item[2]:
                raise SystemExit(f"checksum mismatch: {item[1].name}")
            shutil.copyfile(item[1], target)
        else:
            target.write_bytes(item)
    print(f"built {len(files)} files in {args.out.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
