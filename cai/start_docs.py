#!/usr/bin/env python3
"""Cloudera AI application: build the documentation site (MkDocs) and serve it on CDSW_APP_PORT, 127.0.0.1.

Needs only its own small venv (/home/cdsw/.venv-semantic-workspace-docs), so it runs without the setup job.
No provider call. No access to the workspace state.
"""

import os
import shutil
import subprocess
import sys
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


def prepare_site():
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
    if not run(launch.docs_build_command(mkdocs, launch.DOCS_SITE, ROOT / "mkdocs.yml")):
        print("ERROR: mkdocs build failed; see the lines above.", file=sys.stderr)
        return 1
    return 0


def main():
    code = prepare_site()
    if code:
        return code
    port = launch.app_port(os.environ)
    print(f"Serving {launch.DOCS_SITE} on 127.0.0.1:{port}", flush=True)
    launch.docs_server(launch.DOCS_SITE, port).serve_forever()
    return 0


if not os.environ.get("SEMANTIC_WORKSPACE_NO_MAIN"):
    code = main()
    if code:
        sys.exit(code)
