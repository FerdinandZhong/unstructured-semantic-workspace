"""Default Mistral models are fixed versions, never a moving "-latest" alias."""
import re
from pathlib import Path

import pytest

from semantic_pipeline_v2 import answer_path, ask_verify, concept_catalog, concept_induction, interpreter, ocr, transcribe
from semantic_pipeline_v2.ask_agent import loop

ROOT = Path(__file__).resolve().parent.parent
ALIAS = re.compile(r"[a-z]*(?:stral|xtral)[a-z0-9-]*-latest")
RECORDED = ("RECORDED_MODEL = ", "RECORDED_DECISION_MODEL = ")   # the recordings' names: "-latest" on purpose


def test_no_latest_alias_in_code_and_metadata():
    # The private tree keeps the AMP under amp/; the public export puts it at the root.
    meta = [ROOT / "amp/cai/launch.py", ROOT / "amp/project-metadata.yaml"]
    if not (ROOT / "amp").is_dir():
        meta = [ROOT / "cai/launch.py", ROOT / ".project-metadata.yaml"]
    files = [*(ROOT / "semantic_pipeline_v2").rglob("*.py"), *(ROOT / "benchmarks").rglob("*.py"), *meta]
    hits = [f"{f.relative_to(ROOT)}:{n}" for f in files
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if ALIAS.search(line) and not (f.name == "interpreter.py" and line.startswith(RECORDED))]
    assert not hits, hits


def test_defaults_are_fixed_versions(monkeypatch):
    for name in ("MISTRAL_OCR_MODEL", "MISTRAL_AUDIO_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert ocr.configuration().model == "mistral-ocr-4-1"
    assert transcribe.configuration().model == "voxtral-mini-2602"
    assert answer_path.DEFAULT_ANSWER_MODEL == "mistral-small-2603"
    assert loop.DEFAULT_EVAL_MODEL == "mistral-medium-2604"
    assert interpreter.DEFAULT_MODEL == concept_induction.DEFAULT_MODEL == concept_catalog.DEFAULT_MODEL == "mistral-small-2603"
    assert concept_catalog.DECISION_MODEL == ask_verify.MODEL == "mistral-medium-2604"


def test_recorded_names_are_what_the_shipped_recordings_used():
    assert interpreter.RECORDED_MODEL == "mistral-small-latest"
    assert interpreter.RECORDED_DECISION_MODEL == "mistral-medium-latest"


def test_replays_with_no_model_given_use_the_recorded_names(monkeypatch):
    from semantic_pipeline_v2 import evaluate_mapping as em
    seen = []

    def spy(*args, model, **kwargs):
        seen.append(model)
        raise RuntimeError("stop")
    monkeypatch.setattr(em, "evaluate_interpret", spy)
    with pytest.raises(RuntimeError):
        em.evaluate([], "interpret")
    monkeypatch.setenv("MISTRAL_API_KEY", "fake-key-for-test")
    with pytest.raises(RuntimeError):
        em.evaluate([], "interpret", record=True)
    assert seen == [interpreter.RECORDED_MODEL, interpreter.DEFAULT_MODEL]


def test_offline_catalog_runs_default_to_the_recorded_names(monkeypatch):
    seen = []

    def spy(cache, live=None, model=None):
        seen.append(model)
        raise RuntimeError("stop")
    # Stop at the first chat each run opens, so no recorded reply is needed (the public export has none).
    monkeypatch.setattr(concept_induction, "CachedChat", spy)
    monkeypatch.setattr(interpreter, "CachedChat", spy)
    for run in (concept_catalog.run_dataset, concept_catalog.run_anchored):
        with pytest.raises(RuntimeError):
            run("manufacturing", offline=True)
    assert seen == [interpreter.RECORDED_MODEL] * 2


def test_env_override_still_wins(monkeypatch):
    monkeypatch.setenv("MISTRAL_OCR_MODEL", "my-ocr")
    monkeypatch.setenv("MISTRAL_AUDIO_MODEL", "my-audio")
    assert ocr.configuration().model == "my-ocr"
    assert transcribe.configuration().model == "my-audio"


def test_catalog_cli_offline_replays_under_the_recorded_names():
    args = concept_catalog.build_parser().parse_args(["--dataset", "manufacturing"])
    assert concept_catalog._models(not args.record, args.model, args.decision_model) == (
        interpreter.RECORDED_MODEL, interpreter.RECORDED_DECISION_MODEL)


def test_induction_cli_offline_replays_under_the_recorded_name(monkeypatch):
    seen = []

    class Stop(Exception):
        pass

    def spy(cache, live, model):
        seen.append(model)
        raise Stop
    monkeypatch.setattr(concept_induction, "CachedChat", spy)
    with pytest.raises(Stop):
        concept_induction.main(["--dataset", "manufacturing"])
    assert seen == [interpreter.RECORDED_MODEL]


def test_alias_scan_catches_every_mistral_family_name():
    for name in ("voxtral-mini-latest", "pixtral-large-latest", "mistral-small-latest", "codestral-latest", "magistral-medium-latest"):
        assert ALIAS.search(f'X = "{name}"'), name
