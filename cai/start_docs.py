#!/usr/bin/env python3
"""Cloudera AI application: build the documentation site (MkDocs) and serve it on CDSW_APP_PORT, 127.0.0.1.

Needs only its own small venv (/home/cdsw/.venv-semantic-workspace-docs), so it runs without the setup job.
No provider call. No access to the workspace state.
"""

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

try:
    ROOT = Path(__file__).resolve().parents[1]
except NameError:   # Cloudera AI runs application scripts where __file__ is undefined
    ROOT = next((p for p in (Path("/home/cdsw"), Path.cwd()) if (p / "cai" / "launch.py").is_file()), Path("/home/cdsw"))
sys.path.insert(0, str(ROOT / "cai"))
import launch  # noqa: E402


def run(cmd):
    print("Running:", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=ROOT, env=launch.clean_env(os.environ)).returncode == 0


def prepare_site(target=None):
    venv = launch.DOCS_VENV
    python, mkdocs = venv / "bin" / "python", venv / "bin" / "mkdocs"
    uv = shutil.which("uv")
    if not python.is_file() and not run([uv, "venv", "--python", sys.executable, str(venv)] if uv
                                         else [sys.executable, "-I", "-m", "venv", str(venv)]):
        print("ERROR: could not create the venv of the documentation site.", file=sys.stderr)
        return 1
    requirements = ROOT / "docs-requirements.txt"   # every start: a no-op when met, a repair after a half install or a pull
    if not run([uv, "pip", "install", "--quiet", "--python", str(python), "-r", str(requirements)] if uv
               else launch.docs_install_command(python, requirements)):
        print("ERROR: could not install the documentation requirements.", file=sys.stderr)
        return 1
    if not run(launch.docs_build_command(mkdocs, target or launch.DOCS_SITE, ROOT / "mkdocs.yml")):
        print("ERROR: mkdocs build failed; see the lines above.", file=sys.stderr)
        return 1
    return 0


PAGE = "<!doctype html><meta charset=utf-8><title>Documentation</title><p>{}</p>"


def _page(site, text):
    site.mkdir(parents=True, exist_ok=True)
    (site / "index.html").write_text(PAGE.format(text))


def _build_and_swap(site, build):
    """Build next to the served folder, then swap it in, so the served site is never half built."""
    target = site.with_name(site.name + "-build")
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    if build(target):
        print("ERROR: the documentation site was not built; the application shows an error page.", file=sys.stderr)
        _page(site, "The documentation could not be built. See the application log.")
        return 1
    shutil.rmtree(site, ignore_errors=True)
    target.rename(site)
    print(f"Documentation built: {site}", flush=True)
    return 0


def serve_and_build(site, port, build=None, background=True):
    """Open the port first (the workbench marks an application unreachable when nothing answers within a few minutes;
    a first install and build can take longer), then build. A site from an earlier start is served meanwhile."""
    site = Path(site)
    if not (site / "index.html").is_file():
        _page(site, "The documentation is being built. Reload in a minute.")
    server = launch.docs_server(site, port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    work = lambda: _build_and_swap(site, build or prepare_site)  # noqa: E731
    if background:
        threading.Thread(target=work, daemon=True).start()
    else:
        work()
    return server


def main():
    port = launch.app_port(os.environ)
    print(f"Serving {launch.DOCS_SITE} on 127.0.0.1:{port}", flush=True)
    serve_and_build(launch.DOCS_SITE, port, background=False)
    threading.Event().wait()   # serve until the application is stopped
    return 0


if not os.environ.get("SEMANTIC_WORKSPACE_NO_MAIN"):
    code = main()
    if code:
        sys.exit(code)
