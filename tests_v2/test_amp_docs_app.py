"""AMP docs application (cai/start_docs.py): command lists, paths, the handler and the manifest. No network, no model call."""
import http.client
import importlib.util
import os
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CAI = next(p for p in (ROOT / "amp" / "cai", ROOT / "cai") if (p / "launch.py").is_file())
BASE = CAI.parent                      # amp/ in the source tree, the repository root in the export
MKDOCS = Path(os.environ.get("V2_DOCS_MKDOCS") or "mkdocs-not-set")     # path of a mkdocs with the docs requirements


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launch = load("amp_launch_docs", CAI / "launch.py")
os.environ["SEMANTIC_WORKSPACE_NO_MAIN"] = "1"
import sys  # noqa: E402
sys.path.insert(0, str(CAI))
start_docs = load("amp_start_docs", CAI / "start_docs.py")


def test_build_command_has_config_and_site_and_is_strict_only_on_request():
    """In the workbench a warning of a newer MkDocs must not stop the first AMP task; tests and CI build strictly."""
    cmd = launch.docs_build_command("/v/bin/mkdocs", "/site", "/r/mkdocs.yml")
    assert cmd == ["/v/bin/mkdocs", "build", "-f", "/r/mkdocs.yml", "-d", "/site"]
    assert launch.docs_build_command("/v/bin/mkdocs", "/site", "/r/mkdocs.yml", strict=True)[1:3] == ["build", "--strict"]


def test_docs_paths_and_install_command():
    if not os.environ.get("SEMANTIC_WORKSPACE_DOCS_VENV"):
        assert launch.DOCS_VENV == Path("/home/cdsw/.venv-semantic-workspace-docs")
    if not os.environ.get("SEMANTIC_WORKSPACE_DOCS_SITE"):
        assert launch.DOCS_SITE.name == ".semantic-workspace-docs-site"
    assert launch.docs_install_command("/v/bin/python", "/r/docs-requirements.txt") == \
        ["/v/bin/python", "-I", "-m", "pip", "install", "--quiet", "-r", "/r/docs-requirements.txt"]


def test_server_binds_loopback_and_the_cloudera_port():
    seen = {}

    class Fake:
        def __init__(self, address, handler):
            seen["address"] = address

    assert launch.docs_server("/site", 8781, server_class=Fake)
    assert seen["address"] == ("127.0.0.1", 8781)


def request(site, path):
    server = launch.docs_server(site, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
        conn.request("GET", path)          # http.client sends the path as given
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        server.shutdown()
        server.server_close()


def test_only_the_site_folder_is_served(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("home")
    (tmp_path / "secret.txt").write_text("outside")
    assert request(site, "/") == (200, b"home")
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", f"/{tmp_path}/secret.txt", "//etc/passwd"):
        status, body = request(site, path)
        assert status == 404 and b"outside" not in body and b"root:" not in body, path


def test_child_commands_use_clean_env(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(start_docs.subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setenv("PYTHONPATH", "/injected")
    monkeypatch.setattr(start_docs.launch, "DOCS_VENV", tmp_path / "venv")
    monkeypatch.setattr(start_docs.launch, "DOCS_SITE", tmp_path / "site")
    (tmp_path / "venv/bin").mkdir(parents=True)
    (tmp_path / "venv/bin/mkdocs").write_text("")
    (tmp_path / "venv/bin/python").write_text("")
    assert start_docs.prepare_site() == 0
    assert calls and all("PYTHONPATH" not in kw["env"] for _, kw in calls)
    assert calls[-1][0][1] == "build" and "--strict" not in calls[-1][0]


def prepared(tmp_path, monkeypatch, files):
    calls = []
    monkeypatch.setattr(start_docs.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(start_docs.shutil, "which", lambda name: None)
    monkeypatch.setattr(start_docs.launch, "DOCS_VENV", tmp_path / "venv")
    monkeypatch.setattr(start_docs.launch, "DOCS_SITE", tmp_path / "site")
    (tmp_path / "venv/bin").mkdir(parents=True)
    for name in files:
        (tmp_path / "venv/bin" / name).write_text("")
    assert start_docs.prepare_site() == 0
    return calls


def test_a_half_installed_venv_is_repaired_not_recreated(tmp_path, monkeypatch):
    """Review finding: the install stopped half way (python and mkdocs present, a plugin missing), or the requirements
    changed after a pull. Every start installs again (a no-op when met) and never recreates an existing venv."""
    for files in (("python", "mkdocs"), ("python",)):
        calls = prepared(tmp_path / "-".join(files), monkeypatch, files)
        assert not any("venv" in c[1:4] for c in calls), calls
        assert [c for c in calls if "install" in c and "-r" in c], calls


def test_a_missing_venv_is_created_once(tmp_path, monkeypatch):
    calls = prepared(tmp_path, monkeypatch, ())
    assert sum("venv" in c[1:4] for c in calls) == 1 and calls[-1][1] == "build"


def test_a_failed_build_prints_one_error_line_and_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(start_docs.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))
    monkeypatch.setattr(start_docs.launch, "DOCS_VENV", tmp_path / "venv")
    (tmp_path / "venv/bin").mkdir(parents=True)
    (tmp_path / "venv/bin/mkdocs").write_text("")
    (tmp_path / "venv/bin/python").write_text("")
    assert start_docs.prepare_site() != 0
    err = capsys.readouterr().err
    assert err.startswith("ERROR") and len(err.strip().splitlines()) == 1


def test_manifest_has_the_docs_task_first():
    text = next(p for p in (BASE / "project-metadata.yaml", BASE / ".project-metadata.yaml") if p.is_file()).read_text()
    import yaml
    tasks = yaml.safe_load(text)["tasks"]
    task = next(t for t in tasks if t.get("subdomain") == "semantic-workspace-docs")
    assert task["type"] == "start_application" and task["name"] == "Semantic Workspace docs"
    assert task["script"] == "cai/start_docs.py" and task["cpu"] == 1 and task["memory"] == 2
    assert task["short_summary"] and task["long_summary"]
    assert tasks[0] is task


@pytest.mark.skipif(not MKDOCS.is_file(), reason="set V2_DOCS_MKDOCS to a mkdocs that has the docs requirements")
def test_real_site_builds_in_three_languages(tmp_path):
    cmd = launch.docs_build_command(MKDOCS, tmp_path / "site", BASE / "mkdocs.yml", strict=True)
    done = subprocess.run(cmd, cwd=BASE, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-800:]
    for rel in ("index.html", "zh/index.html", "zh-TW/index.html"):
        assert (tmp_path / "site" / rel).is_file(), rel


def _get(port, path="/"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path)
    resp = conn.getresponse()
    return resp.status, resp.read()


def test_the_port_answers_before_the_build_finishes(tmp_path):
    """Lab finding, 8 December 2026: the first install and build took longer than the workbench's start window and the
    application was marked "endpoint unreachable". The port must answer at once with a building page."""
    site, release, seen = tmp_path / "site", threading.Event(), {}

    def build(target):
        seen["during"] = _get(server.server_address[1])
        release.wait(5)
        (target / "index.html").write_text("built docs")
        return 0

    server = start_docs.serve_and_build(site, 0, build=build, background=True)
    try:
        port = server.server_address[1]
        for _ in range(50):
            if "during" in seen:
                break
            threading.Event().wait(0.05)
        status, body = seen["during"]
        assert status == 200 and b"being built" in body
        release.set()
        for _ in range(100):
            if _get(port)[1] == b"built docs":
                break
            threading.Event().wait(0.05)
        assert _get(port) == (200, b"built docs")
    finally:
        server.shutdown()
        server.server_close()


def test_a_failed_build_keeps_the_port_and_says_so(tmp_path, capsys):
    server = start_docs.serve_and_build(tmp_path / "site", 0, build=lambda target: 1, background=False)
    try:
        status, body = _get(server.server_address[1])
        assert status == 200 and b"could not be built" in body
        assert "ERROR" in capsys.readouterr().err
    finally:
        server.shutdown()
        server.server_close()
