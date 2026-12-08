"""A killed run leaves postmaster.pid behind; recover_stale=True must recover without touching foreign processes."""
import os
from pathlib import Path
import signal
import subprocess
import time

import pytest

from semantic_pipeline_v2._pilot_postgres import PilotDatabaseError, PilotPostgres
from semantic_pipeline_v2.workspace import review_database

PG_BIN = os.environ.get("V2_PG_BIN")
pytestmark = pytest.mark.skipif(not PG_BIN, reason="set V2_PG_BIN to run the stale PostgreSQL pid tests")


def _kill(tmp_path):
    data = tmp_path / "pgdata"
    try:
        with PilotPostgres.start(Path(PG_BIN), data_directory=data) as database:
            database.sql("CREATE TABLE t (v text); INSERT INTO t VALUES ('kept');")
            pid = int((data / "postmaster.pid").read_text().splitlines()[0])
            os.kill(pid, signal.SIGKILL)
            for _ in range(100):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
    except PilotDatabaseError:
        pass  # the cleanup stop of a dead server fails; the pid file is what the test needs
    assert (data / "postmaster.pid").exists()
    return data


def _rows(data):
    with PilotPostgres.start(Path(PG_BIN), data_directory=data, recover_stale=True) as database:
        return database.sql("SELECT v FROM t")


def test_t1_killed_server(tmp_path):
    data = _kill(tmp_path)
    with pytest.raises(PilotDatabaseError, match="already has a server PID"):
        with PilotPostgres.start(Path(PG_BIN), data_directory=data, recover_stale=False):
            pass
    assert _rows(data) == "kept"


def _spied(monkeypatch):
    calls, original = [], PilotPostgres._run

    def spy(self, program, *args, **kwargs):
        calls.append((program, args))
        return original(self, program, *args, **kwargs)

    monkeypatch.setattr(PilotPostgres, "_run", spy)
    return calls


def _no_stop_before_start(calls):
    started = next(i for i, (_, args) in enumerate(calls) if "start" in args)
    return not any(program == "pg_ctl" for program, _ in calls[:started])  # the final stop is the normal one


@pytest.mark.parametrize("decoy", ["own", "named"])
def test_t2_live_unrelated_pid(tmp_path, monkeypatch, decoy):
    """A live process that is not this directory's postmaster is never signalled, even when its command line names
    "postgres" and the data directory (review of 8 December: a loose substring check would have sent it SIGINT)."""
    data = _kill(tmp_path)
    child = None
    if decoy == "named":
        child = subprocess.Popen(["/bin/sh", "-c", "sleep 60", "postgres", "-D", str(data)])
        pid = child.pid
    else:
        pid = os.getpid()
    (data / "postmaster.pid").write_text(f"{pid}\n{data}\n")
    calls = _spied(monkeypatch)
    try:
        assert _rows(data) == "kept"
        assert _no_stop_before_start(calls)
        if child is not None:
            assert child.poll() is None  # still running: not signalled
    finally:
        if child is not None:
            child.kill()
            child.wait()


def test_t6_without_ps_a_live_pid_is_not_removed(tmp_path, monkeypatch):
    """No `ps` (slim image): a pid that exists cannot be classified, so nothing is removed and the start fails cleanly;
    a pid that does not exist is stale and is removed."""
    data = _kill(tmp_path)
    real_run = subprocess.run

    def no_ps(cmd, *args, **kwargs):
        if cmd and cmd[0] == "ps":
            raise FileNotFoundError("ps")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", no_ps)
    (data / "postmaster.pid").write_text(f"{os.getpid()}\n{data}\n")
    with pytest.raises(PilotDatabaseError):
        _rows(data)
    assert (data / "postmaster.pid").exists()
    (data / "postmaster.pid").write_text("999999\n")
    assert _rows(data) == "kept"


@pytest.mark.parametrize("content", ["garbage\nnope\n", ""])
def test_t3_garbage_pid_file(tmp_path, content):
    data = _kill(tmp_path)
    (data / "postmaster.pid").write_text(content)
    assert _rows(data) == "kept"


def test_t4_live_server_of_this_directory(tmp_path):
    data = _kill(tmp_path)
    (data / "postmaster.pid").unlink()
    socket_dir = Path("/tmp") / f"v2-t4-{os.getpid()}"
    socket_dir.mkdir()
    try:
        subprocess.run(
            [str(Path(PG_BIN) / "pg_ctl"), "-D", str(data), "-l", str(socket_dir / "log"), "-w", "-t", "15",
             "-o", f"-c listen_addresses= -c unix_socket_directories={socket_dir} -p 5432", "start"],
            check=True, capture_output=True, env={**os.environ, "LC_ALL": "C"})
        assert (data / "postmaster.pid").exists()
        assert _rows(data) == "kept"
    finally:
        if (data / "postmaster.pid").exists():
            subprocess.run([str(Path(PG_BIN) / "pg_ctl"), "-D", str(data), "-w", "-m", "fast", "stop"],
                           capture_output=True)
        subprocess.run(["rm", "-rf", str(socket_dir)])


def test_t5_review_database_after_kill(tmp_path):
    state = tmp_path / "state"
    try:
        with review_database(state, Path(PG_BIN)) as database:
            database.sql("CREATE TABLE t (v text); INSERT INTO t VALUES ('kept');")
            data = state / "pgdata"
            pid = int((data / "postmaster.pid").read_text().splitlines()[0])
            os.kill(pid, signal.SIGKILL)
            for _ in range(100):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
    except PilotDatabaseError:
        pass
    assert (state / "pgdata" / "postmaster.pid").exists()
    with review_database(state, Path(PG_BIN)) as database:
        assert database.sql("SELECT v FROM t") == "kept"
        with pytest.raises(ValueError, match="already in use"):
            with review_database(state, Path(PG_BIN)):
                pass
