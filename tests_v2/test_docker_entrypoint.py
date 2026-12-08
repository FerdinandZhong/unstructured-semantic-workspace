"""Docker standalone image (plan 2026-11-30-v2-cai-docker-deployment, A2): entrypoint, --host option, .dockerignore. Offline."""
import fnmatch
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


entrypoint = load("docker_entrypoint", ROOT / "deploy" / "docker" / "entrypoint.py")
launch = entrypoint.launch
PG = "/pg/bin"


class Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, executable, argv, env):   # the os.execve seam: the real call never returns
        self.calls.append((argv, {"env": env, "executable": executable}))


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(launch, "probe_pg_bin", lambda python: Path(PG))
    monkeypatch.setattr(launch, "missing_pg_tools", lambda bin_dir: [])
    return Runner()


def test_serve_builds_the_server_command_and_profile_env(run):
    code = entrypoint.main(["serve"], {"PATH": "/bin"}, run)
    command, kwargs = run.calls[0]
    assert code == 0
    assert command[-9:] == ["-m", "semantic_pipeline_v2.workspace_server", "--state-dir", "/data/state",
                            "--import-models", "--host", "0.0.0.0", "--port", "8137"]
    assert all(kwargs["env"][key] == value for key, value in launch.V2_PROFILE.items())
    assert kwargs["env"]["V2_PG_BIN"] == PG


def test_default_command_is_serve(run):
    entrypoint.main([], {}, run)
    assert "semantic_pipeline_v2.workspace_server" in run.calls[0][0]


def test_environment_value_beats_profile_but_empty_does_not(run):
    entrypoint.main(["serve"], {"V2_ASK_AGENT": "0", "V2_ONTOLOGY": ""}, run)
    env = run.calls[0][1]["env"]
    assert env["V2_ASK_AGENT"] == "0"
    assert env["V2_ONTOLOGY"] == launch.V2_PROFILE["V2_ONTOLOGY"]


def test_prepare_without_key_stops_and_starts_nothing(run, capsys):
    assert entrypoint.main(["prepare"], {"MISTRAL_API_KEY": ""}, run) != 0
    assert run.calls == []
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_prepare_passes_options_through(run):
    entrypoint.main(["prepare", "--dataset", "manufacturing", "--hold-out", "MFG-114"], {"MISTRAL_API_KEY": "k"}, run)
    command = run.calls[0][0]
    assert command[command.index("semantic_pipeline_v2.prepare_demo"):] == [
        "semantic_pipeline_v2.prepare_demo", "--state-dir", "/data/state", "--dataset", "manufacturing", "--hold-out", "MFG-114"]
    assert run.calls[0][1]["env"]["V2_PG_BIN"] == PG


@pytest.mark.parametrize("argv, host", [([], "127.0.0.1"), (["--host", "0.0.0.0"], "0.0.0.0")])
def test_server_binds_the_requested_host(monkeypatch, capsys, argv, host):
    from semantic_pipeline_v2 import workspace_server
    bound = []

    class Recording(workspace_server.WorkspaceServer):
        def __init__(self, address, handler):   # no socket is opened
            bound.append(address)
            self.server_port = address[1]

        def serve_forever(self, *args):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    monkeypatch.setattr(workspace_server, "WorkspaceServer", Recording)
    monkeypatch.setattr(sys, "argv", ["workspace_server", "--port", "8137", *argv])
    workspace_server.main()
    assert bound == [(host, 8137)]
    assert f"http://{host}:8137/" in capsys.readouterr().out


def test_prepare_holds_out_the_demo_source_by_default(run):
    entrypoint.main(["prepare"], {"MISTRAL_API_KEY": "k"}, run)
    assert run.calls[0][0][-2:] == ["--hold-out", "MFG-114"]
    run.calls.clear()
    entrypoint.main(["prepare"], {"MISTRAL_API_KEY": "k", "DEMO_HOLD_OUT": "A,B"}, run)
    assert run.calls[0][0][-4:] == ["--hold-out", "A", "--hold-out", "B"]


@pytest.mark.parametrize("argv", [["serve"], ["prepare"]])
def test_missing_postgres_tools_fail_fast(monkeypatch, capsys, argv):
    runner = Runner()
    monkeypatch.setattr(launch, "probe_pg_bin", lambda python: None)
    assert entrypoint.main(argv, {"MISTRAL_API_KEY": "k"}, runner) != 0
    assert runner.calls == []
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def excluded(patterns, path):
    """Docker .dockerignore semantics, enough for this file: last matching pattern wins; `!` re-includes."""
    result = False
    for pattern in patterns:
        negate = pattern.startswith("!")
        body = pattern.lstrip("!").strip("/")
        regex_ok = any(fnmatch.fnmatchcase(part, body) for part in [path] + [
            "/".join(path.split("/")[:i]) for i in range(1, path.count("/") + 1)]) or \
            fnmatch.fnmatchcase(path, body.replace("**/", "*/").replace("**", "*"))
        if body.startswith("**/"):
            regex_ok = regex_ok or any(fnmatch.fnmatchcase(p, body[3:]) for p in path.split("/")) or \
                fnmatch.fnmatchcase(path, body[3:])
        if regex_ok:
            result = not negate
    return result


def patterns():
    lines = (ROOT / ".dockerignore").read_text().splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


@pytest.mark.parametrize("path", [
    ".env", "tokens/key.txt", "qualification/run.py", "tests_v2/test_x.py", "tests_v2/fixtures/a.json",
    "demo_data/manufacturing/evaluation/x.json", "demo_data/manufacturing/semantics/gold_x.json",
    "demo_data/a/exam_1.json", "semantic_pipeline_v2/evaluate_catalog.py", "demo_data/a/heldout.json", "demo_data/a/held-out.json", "demo_data/a/regression_set.json",
    "docs/plans/x.md", ".git/config", "runtime/state",
])
def test_dockerignore_excludes(path):
    assert excluded(patterns(), path), path


@pytest.mark.parametrize("path", [
    "semantic_pipeline_v2/workspace_server.py", "requirements-v2.lock", "multimedia_rag/chunking.py",
    "amp/cai/launch.py", "deploy/docker/entrypoint.py", "docs/design/v2-workspace/index.html",
    "demo_data/manufacturing/scripts/prepare_data.py", "demo_data/manufacturing/documents/a.md", "semantic_pipeline_v2/semantic_retrieval.py",
])
def test_dockerignore_includes(path):
    assert not excluded(patterns(), path), path


def runtime_files():
    from semantic_pipeline_v2 import workspace_server
    design = "docs/design/v2-workspace/"
    files = [design + name for name in workspace_server.ASSETS]
    files += ["multimedia_rag/__init__.py", "multimedia_rag/chunking.py", "multimedia_rag/fields.py",
              "amp/cai/launch.py", "requirements-v2.lock", "demo_data/manufacturing/scripts/prepare_data.py"]
    for folder, pattern in (("demo_data/finance/local/finance_workbook", "*.csv"),
                            ("demo_data/manufacturing/data/native-documents", "*.txt")):
        files += [f"{folder}/{p.name}" for p in (ROOT / folder).glob(pattern)]
    import json
    sources = json.loads((ROOT / "demo_data/extra_sources.json").read_text())
    files += [entry["path"] for entries in sources.values() for entry in entries]
    return files


def test_every_runtime_file_is_in_the_build_context():
    files = runtime_files()
    assert any("finance_workbook" in f for f in files) and any("native-documents" in f for f in files)
    assert [f for f in files if excluded(patterns(), f)] == []


def test_junk_stays_out_of_the_build_context():
    for path in ("docs/design/v2-workspace/app/src/x.tsx", "docs/design/v2-workspace/app/node_modules/a/b.js",
                 "demo_data/manufacturing/documents/docx/a.docx", "demo_data/manufacturing/data/native-documents/5AC0.doc",
                 "docs/design/v2-workspace/ingest-desktop.png", "docs/design/v2-workspace/page-designs.pdf", ".omc/state.json"):
        assert excluded(patterns(), path), path


def test_manufacturing_tables_have_one_source_the_data_stage():
    assert excluded(patterns(), "demo_data/manufacturing/data/csv/x.csv")
    assert "COPY --from=data /app/demo_data/manufacturing/data/csv/" in (ROOT / "deploy/docker/Dockerfile").read_text()


def tool_folder(tmp_path, names=launch.PG_TOOLS):
    for name in names:
        tool = tmp_path / name
        tool.write_text("#!/bin/sh\n")
        tool.chmod(0o755)
    return tmp_path


def test_v2_pg_bin_from_the_environment_skips_the_probe(monkeypatch, tmp_path):
    def probe(python):
        raise AssertionError("probe must not run")
    monkeypatch.setattr(launch, "probe_pg_bin", probe)
    runner = Runner()
    assert entrypoint.main(["serve"], {"V2_PG_BIN": str(tool_folder(tmp_path))}, runner) == 0
    assert runner.calls[0][1]["env"]["V2_PG_BIN"] == str(tmp_path)


def test_unset_v2_pg_bin_uses_the_probe(monkeypatch, tmp_path):
    monkeypatch.setattr(launch, "probe_pg_bin", lambda python: tool_folder(tmp_path))
    runner = Runner()
    assert entrypoint.main(["serve"], {"V2_PG_BIN": ""}, runner) == 0
    assert runner.calls[0][1]["env"]["V2_PG_BIN"] == str(tmp_path)


def test_v2_pg_bin_missing_a_tool_exits_3(tmp_path, capsys):
    runner = Runner()
    assert entrypoint.main(["serve"], {"V2_PG_BIN": str(tool_folder(tmp_path, ("initdb",)))}, runner) == 3
    assert runner.calls == [] and len(capsys.readouterr().err.strip().splitlines()) == 1


def test_image_uses_debian_postgresql_not_pgserver():
    text = (ROOT / "deploy/docker/Dockerfile").read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "pgserver" not in code
    assert "postgresql" in code and "ENV " in code and "V2_PG_BIN=/usr/lib/postgresql/17/bin" in code
    assert "create_main_cluster = false" in code


def test_the_server_replaces_the_entrypoint_so_it_gets_sigterm(run, monkeypatch):
    changed = []
    monkeypatch.setattr(entrypoint.os, "chdir", changed.append)
    entrypoint.main(["serve"], {}, run)
    argv, kwargs = run.calls[0]
    assert kwargs["executable"] == argv[0] and changed == [entrypoint.ROOT]
    assert "subprocess.run" not in (ROOT / "deploy/docker/entrypoint.py").read_text().replace("run=subprocess.run", "")


def test_compose_gives_postgresql_time_to_stop():
    assert "stop_grace_period: 30s" in (ROOT / "deploy/docker/compose.yaml").read_text()


# Tracing, guardrail and provider settings in the compose file (plan 2026-12-07, stage 2A/1).
SETTINGS = ["V2_TRACE_DIR", "PHOENIX_COLLECTOR_ENDPOINT", "V2_TRACE_CONTENT", "V2_TRACE_UI_URL", "V2_GUARD_MODEL",
            "V2_PROVIDER_BASE_URL", "V2_CHAT_BASE_URL", "V2_OCR_BASE_URL", "V2_TRANSCRIBE_BASE_URL", "V2_EMBED_BASE_URL",
            "V2_EMBED_MODEL", "V2_EMBED_DIMENSION", "PHOENIX_API_KEY"]


def compose():
    import yaml
    return yaml.safe_load((ROOT / "deploy" / "docker" / "compose.yaml").read_text())["services"]


def test_compose_passes_every_setting_with_an_empty_default():
    env = compose()["workspace"]["environment"]
    for name in SETTINGS:
        assert env[name] == "${%s:-}" % name, name


def test_phoenix_runs_only_under_the_trace_profile_on_loopback():
    services = compose()
    phoenix = services["phoenix"]
    assert phoenix["profiles"] == ["trace"]
    assert "profiles" not in services["workspace"]
    assert phoenix["image"].startswith("arizephoenix/phoenix:") and not phoenix["image"].endswith(":")
    assert not phoenix["image"].endswith(":latest")
    assert phoenix["ports"] == ["127.0.0.1:${V2_PHOENIX_PORT:-6006}:6006"]
    env = phoenix.get("environment", {})
    assert set(env) == {"PHOENIX_WORKING_DIR", "PHOENIX_ENABLE_AUTH"}              # no secret reaches the collector
    assert env["PHOENIX_ENABLE_AUTH"] == "false"
    assert "depends_on" not in services["workspace"]                                # a plain start never pulls the collector in


def test_host_port_is_a_setting_and_allowed_hosts_follow_it():
    workspace = compose()["workspace"]
    assert workspace["ports"] == ["127.0.0.1:${V2_HOST_PORT:-8137}:8137"]
    assert workspace["environment"]["V2_ALLOWED_HOSTS"] == "localhost:${V2_HOST_PORT:-8137},127.0.0.1:${V2_HOST_PORT:-8137}"


def test_env_example_lists_every_setting_without_a_value():
    lines = (ROOT / "deploy" / "docker" / "env.example").read_text().splitlines()
    for name in SETTINGS + ["V2_HOST_PORT"]:
        found = [line for line in lines if line.lstrip("# ").startswith(name + "=")]
        assert found and all(line.split("=", 1)[1] == "" for line in found), name
