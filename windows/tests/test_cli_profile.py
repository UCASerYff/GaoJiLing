import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from gaojiling.store import MonitorStore, decode_session


LAUNCHER = Path(__file__).resolve().parents[1] / "launch_cli.py"


def cli(profile, *args):
    return subprocess.run(
        [sys.executable, "-B", str(LAUNCHER), *args],
        env={**os.environ, "GAOJILING_DATA_DIR": str(profile), "PYTHONUTF8": "1"},
        capture_output=True, encoding="utf-8", timeout=20,
    )


def fingerprint(directory):
    return {child.name: (child.read_bytes(), child.stat().st_mtime_ns) for child in directory.iterdir()}


def test_inspect_counts_without_repairing_task_or_creating_profile(tmp_path):
    profile = tmp_path / "not-yet-created"
    result = cli(profile, "--inspect")
    assert result.returncode == 0 and result.stdout.splitlines() == ["samples 0", "events 0", "sessions 0"]
    assert not profile.exists()

    store = MonitorStore(profile)
    store.save_session({
        "id": "6a62585a-d452-41b8-b77b-ef71d3f0cac8", "name": "Synthetic active",
        "start": 1735516800, "end": None, "peakCPU": 1.0, "peakMemory": 10,
        "peakTemperature": None, "sampleCount": 1, "cpuTotal": 1.0,
        "lastObserved": 1735516801, "interrupted": None,
    })
    store.close()
    before = fingerprint(profile)
    result = cli(profile, "--inspect")
    assert result.returncode == 0 and result.stdout.splitlines() == ["samples 0", "events 0", "sessions 1"]
    assert fingerprint(profile) == before
    db = sqlite3.connect((profile / "monitor.sqlite").as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        task = decode_session(db.execute("SELECT payload FROM sessions").fetchone()[0])
        assert task["end"] is None and task["interrupted"] is None
    finally:
        db.close()


def test_inspect_reports_unclean_journals_instead_of_stale_counts(tmp_path):
    store = MonitorStore(tmp_path)
    try:
        store.db.execute("PRAGMA wal_autocheckpoint=0")
        store.db.execute("CREATE TABLE uncheckpointed (value INT)")
        store.db.commit()
        wal = tmp_path / "monitor.sqlite-wal"
        assert wal.stat().st_size > 0
        before = fingerprint(tmp_path)
        result = cli(tmp_path, "--inspect")
        assert result.returncode == 1 and "SQLite 日志" in result.stderr and not result.stdout
        assert fingerprint(tmp_path) == before
    finally:
        store.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows profile mutex")
def test_cli_modes_respect_the_same_profile_lock(tmp_path):
    from gaojiling import win32
    from gaojiling.instance import ProfileInstance

    profile = tmp_path / "locked"
    owner = ProfileInstance(profile)
    try:
        assert not owner.existing
        for args in (("--serve", "--no-browser"), ("--no-browser",), ("--inspect",), ()):
            result = cli(profile, *args)
            assert result.returncode == 1 and "资料目录已被搞机灵使用" in result.stderr
        assert cli(profile, "--version").returncode == 0
        assert cli(tmp_path / "different-profile", "--inspect").returncode == 0
        assert not profile.exists()
    finally:
        owner.close()

    # A still-running older desktop or an owner in another session can each
    # prohibit the writer independently.
    for scope in ("Local", "Global"):
        handle = win32.create_mutex(None, False, scope + "\\" + owner.name)
        assert handle
        try:
            assert cli(profile, "--inspect").returncode == 1
        finally:
            win32.close_handle(handle)
    assert cli(profile, "--inspect").returncode == 0
