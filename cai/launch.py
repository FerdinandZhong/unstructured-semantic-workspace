"""Shared pure helpers for the Cloudera AI launch scripts (setup, prepare demo, start app). No side effects on import.

Layout on Cloudera AI (all under /home/cdsw, the only folder jobs and the application share):
  repository   /home/cdsw                              (the AMP checkout)
  app copy     /home/cdsw/.semantic-workspace-app      the code and data the jobs and the app run from
  venv         /home/cdsw/.venv-semantic-workspace     requirements-v2.lock + pgserver
  state        /home/cdsw/.semantic-workspace-state    private PostgreSQL, evidence, catalog

The app copy exists because the V2 state guard refuses a state folder inside the repository, and the repository on
Cloudera AI is /home/cdsw itself. # ponytail: a full copy per setup run (~100 MB); rerun setup after a git pull.
"""

import os
import shutil
from pathlib import Path

HOME = Path("/home/cdsw")
VENV = Path(os.environ.get("SEMANTIC_WORKSPACE_VENV") or HOME / ".venv-semantic-workspace")
APP_DIR = Path(os.environ.get("SEMANTIC_WORKSPACE_APP_DIR") or HOME / ".semantic-workspace-app")
STATE_DIR = Path(os.environ.get("SEMANTIC_WORKSPACE_STATE_DIR") or HOME / ".semantic-workspace-state")
DOCS_VENV = Path(os.environ.get("SEMANTIC_WORKSPACE_DOCS_VENV") or HOME / ".venv-semantic-workspace-docs")
DOCS_SITE = Path(os.environ.get("SEMANTIC_WORKSPACE_DOCS_SITE") or HOME / ".semantic-workspace-docs-site")
PGSERVER = "pgserver==0.1.4"           # PostgreSQL 16 wheels; no root or Docker needed (same pin as the V1 app)
PG_TOOLS = ("initdb", "pg_ctl", "psql")
SUBDOMAIN = "semantic-workspace"       # must match `subdomain` in .project-metadata.yaml
DEFAULT_PORT = 8137
COPY_SKIP = {".git", "__pycache__", ".pytest_cache", "node_modules", ".DS_Store"}
PG_PROBE = "import pathlib, pgserver; print(pathlib.Path(pgserver.__file__).parent / 'pginstall' / 'bin')"
# The v2.5 switches the demo runs with. One source of truth for the application, the prepare job and a Docker entrypoint.
# Not here: V2_PG_BIN and V2_ALLOWED_HOSTS (set per start) and every Iceberg or Trino setting (opt-in through the manifest).
V2_PROFILE = {
    "V2_AMENDMENTS": "1", "V2_ASK_AGENT": "1", "V2_ASK_ONTOLOGY": "1", "V2_ASK_VERIFY": "1", "V2_CONCEPT_GATES": "1", "V2_DOC_CONCEPTS": "1",
    "V2_FORM_FIELDS": "1", "V2_FOUNDATION": "1", "V2_LINK_VERIFY": "flag", "V2_ONTOLOGY": "1", "V2_PROSE_PASS": "1",
    "V2_RECORD_KEYS": "1", "V2_TURN_PASSAGES": "1", "V2_ZH_LINKING": "1", "V2_ZH_SOURCES": "1",
    "V2_LINK_FIXES": "1", "V2_LINK_P2": "1",   # the two rounds of linking improvements, as the demo runs (7 December 2026)
    "V2_ASK_ROUTE": "one",   # Ask starts with one routing call: the measured champion (13 December 2026); "0" gives the earlier chain
    "V2_GATE3_EXAMPLE_UNIT": "1",   # concept gate 3 types a new concept by the unit of its examples
    "V2_DECISION_MODEL": "mistral-medium-2604", "V2_SHORTLIST_MODEL": "mistral-medium-2604",
}
IMPORT_CHECK = """
import semantic_pipeline_v2.workspace_server, semantic_pipeline_v2.prepare_demo
from multimedia_rag.chunking import ChunkConfig
import lancedb, numpy, httpx, yaml, jsonschema, sqlglot
from semantic_pipeline_v2.workspace import DATASETS, load_workspace
print({key: len(load_workspace(key)["sources"]) for key in DATASETS})
"""


def clean_env(environ, **extra):
    """The child environment: injected Python paths removed so the venv's packages cannot be shadowed, and pip's
    "install for the user" default turned off. A Cloudera AI runtime sets that default in a pip configuration file;
    pip cannot install for the user into a venv or under `python -I`, and only PIP_USER=0 overrides the file."""
    env = {k: v for k, v in environ.items() if k not in {"PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE"}}
    env["PIP_USER"] = "0"
    env.update({k: str(v) for k, v in extra.items() if v is not None})
    return env


def run_env(environ, **extra):
    """clean_env plus the version profile; a non-empty value in `environ` (project settings) wins over the profile.
    An empty value counts as unset (Cloudera AI may pass blank variables); set "0" to turn a switch off."""
    return clean_env({**V2_PROFILE, **{k: v for k, v in environ.items() if v != "" or k not in V2_PROFILE}}, **extra)


def app_port(environ):
    """Cloudera AI gives the application its port in CDSW_APP_PORT."""
    return int(environ.get("CDSW_APP_PORT") or DEFAULT_PORT)


def allowed_hosts(environ, subdomain=SUBDOMAIN):
    """V2_ALLOWED_HOSTS for the server: hosts already listed, plus `<subdomain>.<CDSW_DOMAIN>` and
    `<subdomain>-*.<CDSW_DOMAIN>` when the domain is known. A workbench (2.1, 9 December 2026) serves the application
    at `<subdomain>-<random suffix>.<CDSW_DOMAIN>`; the server reads `*` as one run of lowercase letters and digits."""
    hosts = [h.strip() for h in environ.get("V2_ALLOWED_HOSTS", "").split(",") if h.strip()]
    domain = environ.get("CDSW_DOMAIN", "").strip().strip(".")
    if domain:
        name = environ.get("SEMANTIC_WORKSPACE_SUBDOMAIN") or subdomain
        for public in (f"{name}.{domain}", f"{name}-*.{domain}"):
            if public not in hosts:
                hosts.append(public)
    return ",".join(hosts)


def module_command(python, module, *args):
    """`-s` drops user site-packages; the app copy is the working directory, so `-m` finds the package."""
    return [str(python), "-s", "-m", module, *map(str, args)]


def check_command(python):
    """Post-install check: imports and both workspaces load from the app copy (offline)."""
    return [str(python), "-s", "-c", IMPORT_CHECK]


def server_command(python, port, state_dir):
    return module_command(python, "semantic_pipeline_v2.workspace_server",
                          "--port", port, "--state-dir", state_dir, "--import-models")


def docs_install_command(python, requirements):
    return [str(python), "-I", "-m", "pip", "install", "--quiet", "-r", str(requirements)]


def docs_build_command(mkdocs, site, config, strict=False):
    """Not strict in the workbench: a warning of a newer MkDocs must not stop the application. Tests build strictly."""
    return [str(mkdocs), "build", *(["--strict"] if strict else []), "-f", str(config), "-d", str(site)]


def docs_server(site, port, server_class=None):
    """Loopback server for the built docs site. SimpleHTTPRequestHandler drops `..` and absolute parts of a path,
    so nothing outside `site` is served."""
    from functools import partial
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    return (server_class or ThreadingHTTPServer)(("127.0.0.1", port), partial(SimpleHTTPRequestHandler, directory=str(site)))


def prepare_command(python, state_dir, hold_out=()):
    extra = [arg for source in hold_out for arg in ("--hold-out", source)]
    return module_command(python, "semantic_pipeline_v2.prepare_demo", "--state-dir", state_dir, *extra)


def hold_outs(environ):
    """Sources the prepare job leaves new for the live ingest part of the demo (comma-separated)."""
    raw = environ.get("DEMO_HOLD_OUT", "MFG-114")
    return [s.strip() for s in raw.split(",") if s.strip()]


def missing_pg_tools(bin_dir):
    bin_dir = Path(bin_dir) if bin_dir else None
    return [t for t in PG_TOOLS if bin_dir is None or not (bin_dir / t).is_file() or not os.access(bin_dir / t, os.X_OK)]


def copy_app(root, target):
    """Refresh the app copy from the repository's visible top-level entries (hidden folders such as caches, venvs and
    the copy itself are skipped). Files only the copy holds, such as downloaded data, are kept."""
    root, target = Path(root).resolve(), Path(target).resolve()
    if target == root or target in root.parents:
        raise ValueError("The app copy must not contain the repository")
    target.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(*COPY_SKIP)
    for entry in sorted(root.iterdir()):
        if entry.name.startswith(".") or entry.is_symlink():
            continue
        if entry.is_dir():
            shutil.copytree(entry, target / entry.name, ignore=ignore, dirs_exist_ok=True)
        else:
            shutil.copy2(entry, target / entry.name)
    return target


def probe_pg_bin(python):
    """The `pginstall/bin` folder of the pgserver package in the venv (this is where V2_PG_BIN comes from), or None."""
    import subprocess
    try:
        out = subprocess.run([str(python), "-I", "-c", PG_PROBE], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None
