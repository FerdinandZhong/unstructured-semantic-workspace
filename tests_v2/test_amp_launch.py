"""AMP launch helpers (plan 2026-11-23-v2-zh-amp, A2, AMP-T2): pure functions only; nothing is installed or started."""
import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The source tree keeps the launchers in amp/cai; the exported repository has them in cai/.
PATH = next(p for p in (ROOT / "amp" / "cai" / "launch.py", ROOT / "cai" / "launch.py") if p.is_file())
spec = importlib.util.spec_from_file_location("amp_launch", PATH)
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)


def test_injected_python_paths_are_removed_and_extras_added():
    env = launch.clean_env({"PATH": "/bin", "PYTHONPATH": "/x", "PYTHONHOME": "/y", "PYTHONUSERBASE": "/z"},
                           V2_PG_BIN=Path("/pg/bin"), SKIPPED=None)
    assert env == {"PATH": "/bin", "V2_PG_BIN": "/pg/bin", "PIP_USER": "0"}


def test_port_comes_from_cdsw_app_port():
    assert launch.app_port({"CDSW_APP_PORT": "8090"}) == 8090
    assert launch.app_port({}) == launch.DEFAULT_PORT


@pytest.mark.parametrize("environ, expected", [
    ({}, ""),
    ({"CDSW_DOMAIN": "ml-1234.example.cloudera.site"},
     "semantic-workspace.ml-1234.example.cloudera.site,semantic-workspace-*.ml-1234.example.cloudera.site"),
    ({"CDSW_DOMAIN": "d.example.org.", "V2_ALLOWED_HOSTS": " a.example.org ,"}, "a.example.org,semantic-workspace.d.example.org,semantic-workspace-*.d.example.org"),
    ({"CDSW_DOMAIN": "d.example.org", "SEMANTIC_WORKSPACE_SUBDOMAIN": "sw2"}, "sw2.d.example.org,sw2-*.d.example.org"),
    ({"CDSW_DOMAIN": "d.example.org", "V2_ALLOWED_HOSTS": "semantic-workspace.d.example.org"},
     "semantic-workspace.d.example.org,semantic-workspace-*.d.example.org"),
])
def test_allowed_hosts(environ, expected):
    assert launch.allowed_hosts(environ) == expected


def test_subdomain_matches_the_manifest():
    manifest = next(p for p in (ROOT / "amp" / "project-metadata.yaml", ROOT / ".project-metadata.yaml") if p.is_file())
    assert f"subdomain: {launch.SUBDOMAIN}\n" in manifest.read_text()


def test_command_lines():
    assert launch.server_command("/v/bin/python", 8090, "/s") == [
        "/v/bin/python", "-s", "-m", "semantic_pipeline_v2.workspace_server",
        "--port", "8090", "--state-dir", "/s", "--import-models"]
    assert launch.prepare_command("/v/bin/python", "/s", ["MFG-114", "x"]) == [
        "/v/bin/python", "-s", "-m", "semantic_pipeline_v2.prepare_demo", "--state-dir", "/s",
        "--hold-out", "MFG-114", "--hold-out", "x"]
    assert launch.check_command("/p")[:3] == ["/p", "-s", "-c"]


def test_hold_outs():
    assert launch.hold_outs({}) == ["MFG-114"]
    assert launch.hold_outs({"DEMO_HOLD_OUT": ""}) == []
    assert launch.hold_outs({"DEMO_HOLD_OUT": "a, b"}) == ["a", "b"]


def test_missing_pg_tools(tmp_path):
    assert launch.missing_pg_tools(None) == list(launch.PG_TOOLS)
    for name in ("initdb", "psql"):
        (tmp_path / name).write_text("")
        os.chmod(tmp_path / name, 0o755)
    assert launch.missing_pg_tools(tmp_path) == ["pg_ctl"]


def test_copy_app_skips_hidden_entries_and_keeps_downloaded_data(tmp_path):
    repo, app = tmp_path / "repo", tmp_path / "repo" / ".semantic-workspace-app"
    (repo / "pkg" / "__pycache__").mkdir(parents=True)
    (repo / "pkg" / "a.py").write_text("1")
    (repo / "pkg" / "__pycache__" / "a.pyc").write_text("x")
    (repo / ".venv-x").mkdir()
    (repo / "top.txt").write_text("t")
    launch.copy_app(repo, app)
    (app / "pkg" / "downloaded.csv").write_text("d")
    (repo / "pkg" / "a.py").write_text("2")
    launch.copy_app(repo, app)
    assert sorted(p.relative_to(app).as_posix() for p in app.rglob("*")) == [
        "pkg", "pkg/a.py", "pkg/downloaded.csv", "top.txt"]
    assert (app / "pkg" / "a.py").read_text() == "2"
    with pytest.raises(ValueError):
        launch.copy_app(repo, repo)


# ---- version profile (task A4): the AMP runs v2.5 the way the demo runs it ----
EXPECTED_KEYS = {
    "V2_AMENDMENTS", "V2_ASK_AGENT", "V2_ASK_ONTOLOGY", "V2_ASK_VERIFY", "V2_CONCEPT_GATES", "V2_DOC_CONCEPTS", "V2_FORM_FIELDS",
    "V2_FOUNDATION", "V2_LINK_VERIFY", "V2_ONTOLOGY", "V2_PROSE_PASS", "V2_RECORD_KEYS", "V2_TURN_PASSAGES",
    "V2_ZH_LINKING", "V2_ZH_SOURCES", "V2_DECISION_MODEL", "V2_SHORTLIST_MODEL",
    "V2_LINK_FIXES", "V2_LINK_P2",    # the two rounds of linking improvements: in the profile since 7 December 2026
    "V2_ASK_ROUTE", "V2_GATE3_EXAMPLE_UNIT"}    # the measured Ask champion and gate 3 by example unit: since 13 December 2026


def _run_script(monkeypatch, tmp_path, name, environ):
    """Run main() of an AMP script with the process start faked; return the environment it hands to the child."""
    script_spec = importlib.util.spec_from_file_location(f"amp_{name}", PATH.parent / f"{name}.py")
    module = importlib.util.module_from_spec(script_spec)
    monkeypatch.setenv("SEMANTIC_WORKSPACE_NO_MAIN", "1")
    script_spec.loader.exec_module(module)
    (tmp_path / "venv" / "bin").mkdir(parents=True)
    (tmp_path / "venv" / "bin" / "python").write_text("")
    seen = {}
    monkeypatch.setattr(module.launch, "VENV", tmp_path / "venv")
    monkeypatch.setattr(module.launch, "APP_DIR", tmp_path)
    monkeypatch.setattr(module.launch, "probe_pg_bin", lambda python: tmp_path)
    monkeypatch.setattr(module.launch, "missing_pg_tools", lambda bin_dir: [])
    monkeypatch.setattr(module.subprocess, "run", lambda cmd, **kw: seen.update(kw) or type("R", (), {"returncode": 0})())
    monkeypatch.setattr(module.os, "environ", environ)
    assert module.main() == 0
    return module.launch, seen["env"]


def test_profile_has_the_demo_switches():
    assert set(launch.V2_PROFILE) == EXPECTED_KEYS
    assert launch.V2_PROFILE["V2_LINK_VERIFY"] == "flag"
    assert launch.V2_PROFILE["V2_LINK_FIXES"] == launch.V2_PROFILE["V2_LINK_P2"] == "1"
    assert launch.V2_PROFILE["V2_ASK_ROUTE"] == "one" and launch.V2_PROFILE["V2_GATE3_EXAMPLE_UNIT"] == "1"
    assert launch.V2_PROFILE["V2_DECISION_MODEL"] == launch.V2_PROFILE["V2_SHORTLIST_MODEL"] == "mistral-medium-2604"


def test_app_start_applies_the_profile(monkeypatch, tmp_path):
    _, env = _run_script(monkeypatch, tmp_path, "start_app", {"PATH": "/bin"})
    assert {k: env[k] for k in EXPECTED_KEYS} == launch.V2_PROFILE


def test_environment_value_beats_the_profile(monkeypatch, tmp_path):
    _, env = _run_script(monkeypatch, tmp_path, "start_app", {"V2_ASK_AGENT": "0", "V2_DECISION_MODEL": "m"})
    assert env["V2_ASK_AGENT"] == "0" and env["V2_DECISION_MODEL"] == "m"
    assert env["V2_ONTOLOGY"] == "1"


def test_prepare_demo_applies_the_same_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MISTRAL_API_KEY", "x")
    module_launch, env = _run_script(monkeypatch, tmp_path, "prepare_demo", {"MISTRAL_API_KEY": "x"})
    assert {k: env[k] for k in EXPECTED_KEYS} == launch.V2_PROFILE
    start_launch, _ = _run_script(monkeypatch, tmp_path / "b", "start_app", {})
    assert module_launch.V2_PROFILE is start_launch.V2_PROFILE   # one source of truth, loaded from the same file


def test_profile_values_hold_no_host_path_or_secret():
    for key, value in launch.V2_PROFILE.items():
        assert not any(bad in value for bad in ("://", "/", ".com", "\\", "@")), key
        assert not key.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")), key   # V2_RECORD_KEYS is a switch, not a key
        assert len(value) < 40 and not value.startswith(("sk-", "eyJ")), key


def test_empty_environment_value_falls_back_to_the_profile():
    env = launch.run_env({"V2_ASK_AGENT": "", "V2_ONTOLOGY": "0"})
    assert env["V2_ASK_AGENT"] == "1" and env["V2_ONTOLOGY"] == "0"


def test_clean_env_turns_the_runtime_pip_user_default_off():
    """Lab finding, 8 December 2026: the Cloudera AI runtime makes pip install "for the user" (a pip configuration
    file; a PIP_USER variable does the same). In the venv, and under `python -I`, pip then stops with "Can not perform
    a '--user' install" and the setup job fails. Removing the variable is not enough: only PIP_USER=0 overrides a file
    (reproduced locally with PIP_CONFIG_FILE)."""
    for given in ({}, {"PIP_USER": "1"}, {"PIP_USER": "true"}):
        env = launch.clean_env({"PATH": "/bin", "PIP_INDEX_URL": "https://mirror.example/simple", **given})
        assert env["PIP_USER"] == "0" and env["PIP_INDEX_URL"] == "https://mirror.example/simple"
