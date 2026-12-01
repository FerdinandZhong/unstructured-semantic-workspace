#!/usr/bin/env python3
"""Container entrypoint: `serve` (default) starts the Semantic Workspace; `prepare` builds the demo state with live Mistral calls.

The environment comes from launch.py, found in amp/cai/ or cai/ (the v2.5 profile; a non-empty variable wins) plus V2_PG_BIN from the
pgserver package. State lives in /data/state (a volume). One container, one replica: the state has a single lock.
"""
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The public export keeps the helper in cai/ (amp/export.py); the source tree in amp/cai/.
_spec = importlib.util.spec_from_file_location(
    "launch", next(p for p in (ROOT / "amp/cai/launch.py", ROOT / "cai/launch.py") if p.is_file()))
launch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launch)

STATE = "/data/state"


def main(argv, environ, exec_=os.execve):
    command, rest = (argv[0], argv[1:]) if argv else ("serve", [])
    if command == "prepare":
        if not environ.get("MISTRAL_API_KEY"):
            print("ERROR: prepare needs MISTRAL_API_KEY (set it in the shell or in the env file).", file=sys.stderr)
            return 2
        if "--hold-out" not in rest:   # like the AMP: leave the demo source new for the live ingest part
            rest += [a for source in launch.hold_outs(environ) for a in ("--hold-out", source)]
        args = ["semantic_pipeline_v2.prepare_demo", "--state-dir", STATE, *rest]
    elif command == "serve" and not rest:
        args = ["semantic_pipeline_v2.workspace_server", "--state-dir", STATE, "--import-models", "--host", "0.0.0.0", "--port", "8137"]
    else:
        print("ERROR: usage: entrypoint.py [serve | prepare [--dataset D] [--hold-out ID] [--source S]]", file=sys.stderr)
        return 2
    # The image sets V2_PG_BIN (Debian's PostgreSQL); a source tree or the AMP finds the pgserver package instead.
    pg_bin = Path(environ["V2_PG_BIN"]) if environ.get("V2_PG_BIN") else launch.probe_pg_bin(sys.executable)
    if launch.missing_pg_tools(pg_bin):
        print("ERROR: PostgreSQL tools (initdb, pg_ctl, psql) are missing; rebuild the image.", file=sys.stderr)
        return 3
    env = launch.run_env(environ, V2_PG_BIN=pg_bin)
    # Replace this process: the server becomes PID 1 and gets Docker's SIGTERM, so PostgreSQL stops cleanly.
    os.chdir(ROOT)
    command = launch.module_command(sys.executable, *args)
    exec_(command[0], command, env)
    return 0   # only a test seam returns


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
