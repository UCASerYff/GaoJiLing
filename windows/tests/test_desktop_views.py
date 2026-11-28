from ctypes import wintypes
import os
import sys
import time
from types import ModuleType, SimpleNamespace

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop lifecycle")


def test_missing_webview_and_edge_uses_the_configured_browser(monkeypatch):
    from gaojiling import desktop

    host = desktop.Desktop.__new__(desktop.Desktop)
    host.backend = None
    host.view_backend = "webview2"
    url = "http://127.0.0.1:8765/"
    opens = []
    monkeypatch.setattr(desktop.webbrowser, "open", opens.append)

    host._fallback_view("main", url, "webview2")

    assert host.view_backend == "browser"
    assert opens == [url]


def test_app_window_registers_process_before_probing_webview2(tmp_path, monkeypatch):
    from gaojiling import appwindow, win32

    webview = ModuleType("webview")
    webview.__path__ = []
    platforms = ModuleType("webview.platforms")
    platforms.winforms = SimpleNamespace(renderer="unavailable")
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setitem(sys.modules, "webview.platforms", platforms)
    monkeypatch.setattr(win32, "setup_dpi", lambda: None)

    assert appwindow.run("http://127.0.0.1:8765/", tmp_path, dark=False) == 3
    assert (tmp_path / appwindow.PROCESS).read_text(encoding="ascii") == str(os.getpid())
    assert not (tmp_path / appwindow.READY).exists()


def test_owned_view_contains_descendants_and_closes_only_its_job(tmp_path):
    from gaojiling import ownedview

    marker = tmp_path / "owned-pids"
    script = (
        "import os, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(30)'])\n"
        "Path(sys.argv[1]).write_text(f'{os.getpid()} {child.pid}', encoding='ascii')\n"
        "time.sleep(30)\n"
    )
    process = ownedview.OwnedView([sys.executable, "-I", "-c", script, str(marker)])
    handles = []
    wait = ownedview.win._api(ownedview.win.kernel, "WaitForSingleObject", wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    try:
        deadline = time.monotonic() + 10
        pids = []
        while time.monotonic() < deadline:
            try:
                pids = [int(pid) for pid in marker.read_text(encoding="ascii").split()]
            except FileNotFoundError:
                pass
            if len(pids) == 2:
                break
            assert process.is_running()
            time.sleep(0.05)
        assert len(pids) == 2 and all(process.owns(pid) for pid in pids)
        assert not process.owns(os.getpid())
        handles = [ownedview._open_process(0x100000, False, pid) for pid in pids]  # SYNCHRONIZE
        assert all(handles)
        process.close()
        assert all(wait(handle, 3000) == 0 for handle in handles)
    finally:
        process.close()
        for handle in handles:
            if handle:
                ownedview.win.close_handle(handle)


def test_repeated_open_waits_for_one_replacement_window(tmp_path, monkeypatch):
    from gaojiling import desktop

    class Process:
        running = True
        closed = False

        def is_running(self):
            return self.running

        def close(self):
            self.closed = True

    host = desktop.Desktop.__new__(desktop.Desktop)
    host.stopping = False
    host.url = "http://127.0.0.1:8765/"
    host.view_backend = "webview2"
    host.profile = tmp_path
    profile = tmp_path / "window-abcdefgh"
    profile.mkdir()
    process = Process()
    view = desktop._View(process, profile, host.url, 0, host.view_backend, ready=True)
    host.views = {"main": view}
    monkeypatch.setattr(desktop, "_view_handle", lambda *_: None)
    started = []
    host._launch_view = lambda *arguments: started.append(arguments)
    from gaojiling import viewprofiles

    monkeypatch.setattr(viewprofiles, "owned_by_current_user", lambda *_: True)
    host._open_view()
    host._open_view()
    assert (profile / desktop.CLOSE).is_file() and not started and not process.closed
    process.running = False
    host._poll_views(time.monotonic())
    assert process.closed and host.views == {} and not profile.exists()
    assert started == [("main", host.url, "webview2")]


@pytest.mark.parametrize("already_open", [False, True])
def test_explicit_open_is_retained_until_edge_readiness_poll(tmp_path, monkeypatch, already_open):
    from gaojiling import desktop

    class Process:
        running = True

        def is_running(self):
            return self.running

        def close(self):
            self.running = False

    host = desktop.Desktop.__new__(desktop.Desktop)
    host.stopping = False
    host.url = "http://127.0.0.1:8765/"
    host.view_backend = "edge-app"
    host.profile = tmp_path
    profile = tmp_path / "window-abcdefgh"
    profile.mkdir()
    process = Process()
    view = desktop._View(process, profile, host.url, time.monotonic() + 25, host.view_backend)
    host.views = {"main": view}
    started = []
    host._launch_view = lambda *arguments: started.append(arguments)
    monkeypatch.setattr(desktop, "_view_handle", lambda *_: None)

    host._open_view()
    host._open_view()
    assert view.reopen == (host.url, "edge-app") and not started
    if already_open:
        activated = []
        monkeypatch.setattr(desktop, "_view_handle", lambda *_: 37)
        monkeypatch.setattr(desktop.win, "is_iconic", lambda _: False)
        monkeypatch.setattr(desktop.win, "set_foreground", activated.append)
        host._poll_views(time.monotonic())
        assert activated == [37] and view.ready and view.reopen is None and not started
        monkeypatch.setattr(desktop, "_view_handle", lambda *_: None)

    process.running = False
    host._poll_views(time.monotonic())
    assert started == ([] if already_open else [("main", host.url, "edge-app")])


def test_forced_window_close_preserves_profile_until_job_is_gone(tmp_path):
    from gaojiling import desktop, viewprofiles

    host = desktop.Desktop.__new__(desktop.Desktop)
    host.profile = tmp_path
    signals = tmp_path / "window-abcdefgh"
    signals.mkdir()
    calls = []
    process = SimpleNamespace(is_running=lambda: True, close=lambda: calls.append("job closed"))
    view = desktop._View(process, signals, "http://127.0.0.1:8765/", 0, "webview2")
    host.views = {"main": view}
    host._drop_view("main", view)
    assert host.views == {} and calls == ["job closed"]
    assert signals.is_dir() and not (signals / viewprofiles._RETIRED).exists()


def test_profile_sweep_requires_retirement_or_unoccupied_old_browser_evidence(tmp_path, monkeypatch):
    from gaojiling import viewprofiles as profiles

    root = tmp_path / "DesktopWebView"
    root.mkdir()
    old = time.time() - profiles._ORPHAN_AGE - 10
    monkeypatch.setattr(profiles, "owned_by_current_user", lambda *_: True)
    processes = [(os.getpid(), "python.exe"), (2048, "msedgewebview2.exe")]
    monkeypatch.setattr(profiles, "windows_process_entries", lambda: processes)

    def make(name, pid=None):
        path = root / name
        path.mkdir()
        if pid:
            (path / profiles.PROCESS).write_text(str(pid), encoding="ascii")
            (path / "private-abcdefgh" / "WebView2" / "EBWebView").mkdir(parents=True)
        return path

    legacy = make("window-aaaaaaaa", 4096)
    retired = make("window-bbbbbbbb", 4097)
    copied = make("window-cccccccc", 4098)
    foreign = make("window-dddddddd", 4099)
    unknown = make("window-eeeeeeee")
    new = make("window-ffffffff", 4100)
    (foreign / "notes.txt").write_text("preserve", encoding="ascii")
    profiles._write_retired(retired, profiles.checked_stat(retired))
    (copied / profiles._RETIRED).write_bytes((retired / profiles._RETIRED).read_bytes())
    for path in (legacy, retired, copied, foreign, unknown):
        os.utime(path, (old, old))

    profiles.collect_stale(root)
    assert not retired.exists()
    assert all(path.exists() for path in (legacy, copied, foreign, unknown, new))
    # Even with no known browser executable, the PID included in a legacy marker must be gone.
    processes[:] = [(os.getpid(), "python.exe"), (4096, "unknown.exe")]
    profiles.collect_stale(root)
    assert legacy.exists()
    processes.pop()
    profiles.collect_stale(root)
    assert not legacy.exists()
    assert all(path.exists() for path in (copied, foreign, unknown, new))


def test_profile_sweep_keeps_blocked_and_incompletely_scanned_trees(tmp_path, monkeypatch):
    from gaojiling import viewprofiles as profiles

    root = tmp_path / "DesktopWebView"
    signals = root / "window-abcdefgh"
    payload = signals / "EdgeApp"
    payload.mkdir(parents=True)
    (payload / "Local State").touch()
    (payload / "blocked").write_bytes(b"blocked")
    profiles._write_retired(signals, profiles.checked_stat(signals))
    old = time.time() - profiles._ORPHAN_AGE - 10
    os.utime(signals, (old, old))
    monkeypatch.setattr(profiles, "owned_by_current_user", lambda *_: True)
    real_blocked = profiles.blocked
    monkeypatch.setattr(profiles, "blocked", lambda info: info.st_size == 7 or real_blocked(info))
    profiles.collect_stale(root)
    assert signals.exists() and (signals / profiles._RETIRED).exists()
    monkeypatch.setattr(profiles, "blocked", real_blocked)
    monkeypatch.setattr(profiles, "_MAX_TREE", 1)
    profiles.collect_stale(root)
    assert signals.exists() and (payload / "Local State").exists()


def test_orphan_process_check_distinguishes_frozen_bootloader_and_other_owners(monkeypatch):
    from gaojiling import viewprofiles as profiles

    monkeypatch.setattr(profiles.sys, "frozen", True, raising=False)
    executable = profiles.Path(sys.executable).name
    entries = [(os.getpid(), executable), (os.getppid(), executable)]
    monkeypatch.setattr(profiles, "windows_process_entries", lambda: entries)
    assert profiles._confirmed_orphan(23)
    entries.append((23, "unknown.exe"))
    assert not profiles._confirmed_orphan(23)
    entries[-1] = (24, "GaoJiLing.exe")
    assert not profiles._confirmed_orphan(23)
    entries.clear()
    assert not profiles._confirmed_orphan(23)


def test_retired_cleanup_preserves_new_file_discovered_after_inventory(tmp_path):
    from gaojiling import viewprofiles as profiles

    signals = tmp_path / "window-abcdefgh"
    payload = signals / "EdgeApp"
    payload.mkdir(parents=True)
    (payload / "Local State").touch()
    profiles._write_retired(signals, profiles.checked_stat(signals))
    before = profiles.checked_stat(signals)
    deadline = time.monotonic() + 3
    _, discovered = profiles._bounded_layout(signals, deadline)
    new = payload / "appeared-later"
    new.write_bytes(b"preserve")

    with pytest.raises(OSError):
        profiles._remove_profile(signals, before, discovered, deadline)
    assert new.read_bytes() == b"preserve"
    assert (signals / profiles._RETIRED).is_file()


def test_edge_window_uses_only_the_owned_visible_edge_window(monkeypatch):
    from gaojiling import ownedview

    win = ownedview.win
    process = ownedview.OwnedView.__new__(ownedview.OwnedView)
    process.owns = lambda pid: pid == 7
    windows = {11: (True, "Chrome_WidgetWin_1", 2), 12: (False, "Chrome_WidgetWin_1", 7),
               13: (True, "OtherWindow", 7), 14: (True, "Chrome_WidgetWin_1", 7)}

    def enumerate_windows(callback, param):
        for hwnd in windows:
            if not callback(hwnd, param):
                break

    def class_name(hwnd, buffer, _size):
        buffer.value = windows[hwnd][1]
        return len(buffer.value)

    def process_id(hwnd, pointer):
        pointer._obj.value = windows[hwnd][2]

    monkeypatch.setattr(win, "enum_windows", enumerate_windows)
    monkeypatch.setattr(win, "window_visible", lambda hwnd: windows[hwnd][0])
    monkeypatch.setattr(ownedview, "_get_window_class", class_name)
    monkeypatch.setattr(win, "window_pid", process_id)
    assert process.edge_window() == 14
