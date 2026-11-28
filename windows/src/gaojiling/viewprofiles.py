"""Reclaim abandoned per-window browser profiles inside GaoJiLing's own directory."""

from __future__ import annotations

import os
from pathlib import Path
import re
import stat
import sys
import time

from gaojiling.appwindow import CLOSE, CLOSING, NAVIGATION, PROCESS, READY
from gaojiling.errors import AppError
from gaojiling.filemeta import blocked, checked_stat, directory_entries, identity, local_path, open_regular
from gaojiling.filesafety import owned_by_current_user
from gaojiling.winmetrics import windows_process_entries


_WINDOW = re.compile(r"window-[a-z0-9_]{8}\Z")
_PRIVATE = re.compile(r"private-[a-z0-9_]{8}\Z")
_RETIRED = "gaojiling-view-retired"
_PROOF = "com.gaoseries.GaoJiLing/DesktopWebView/retired-v1"
_SIGNALS = {CLOSE, CLOSING, NAVIGATION, PROCESS, READY, _RETIRED, Path(NAVIGATION).with_suffix(".pending").name}
_BROWSERS = {"msedge.exe", "msedgewebview2.exe", "gaojiling.exe", "python.exe", "pythonw.exe"}
_ORPHAN_AGE = 7 * 86400
_RETIRED_AGE = 60
_MAX_CANDIDATES = 80
_MAX_TREE = 12000
_MAX_DEPTH = 32


def _managed_directory(path):
    info = checked_stat(path)
    if not stat.S_ISDIR(info.st_mode) or not info.st_ino or not owned_by_current_user(path, info):
        raise AppError("无法确认窗口缓存目录归属。")
    return info


def _read_signal(path, limit):
    fd, info = open_regular(path)
    with os.fdopen(fd, "rb") as handle:
        return handle.read(limit + 1) if info.st_size <= limit else b""


def _bounded_layout(path, deadline):
    """Inspect a bounded tree without opening profile data or following links."""
    pending = [(path, 0, checked_stat(path))]
    first_level = {}
    discovered = []
    count = 0
    while pending:
        folder, depth, expected = pending.pop()
        if depth >= _MAX_DEPTH or time.monotonic() >= deadline:
            return None
        with directory_entries(folder, expected) as entries:
            for entry in entries:
                count += 1
                if count > _MAX_TREE or time.monotonic() >= deadline:
                    return None
                child = Path(entry.path)
                # Unlike DirEntry.stat on Windows, lstat supplies the identity needed at removal.
                info = child.lstat()
                if blocked(info) or not info.st_ino:
                    return None
                is_directory = stat.S_ISDIR(info.st_mode)
                if not is_directory and not stat.S_ISREG(info.st_mode):
                    return None
                if depth == 0:
                    known = (entry.name == "EdgeApp" or _PRIVATE.fullmatch(entry.name)) if is_directory else entry.name in _SIGNALS
                    if not known:
                        return None
                    first_level[entry.name] = info
                if is_directory:
                    pending.append((child, depth + 1, info))
                discovered.append((child, info))
    return first_level, discovered


def _legacy_profile_pid(path, entries):
    payloads = [name for name, info in entries.items() if stat.S_ISDIR(info.st_mode)]
    if len(payloads) != 1:
        return None
    folder = payloads[0]
    if folder == "EdgeApp":
        if stat.S_ISREG(checked_stat(path / folder / "Local State").st_mode):
            return 0  # Recognized Edge data with no PID marker by design.
        return None
    if PROCESS in entries and stat.S_ISDIR(checked_stat(path / folder / "WebView2" / "EBWebView").st_mode):
        value = _read_signal(path / PROCESS, 10).strip()
        if value.isdigit() and 0 < int(value) <= 0xFFFFFFFF:
            return int(value)
    return None


def _confirmed_orphan(pid):
    processes = windows_process_entries()
    own_pid = os.getpid()
    executable = Path(sys.executable).name.casefold()
    names = _BROWSERS | {executable}
    if processes is None or not any(item_pid == own_pid for item_pid, _ in processes):
        return False
    parent_pid = os.getppid() if getattr(sys, "frozen", False) else None
    # Keep ambiguous legacy profiles whenever another desktop/renderer could still access one.
    for item_pid, name in processes:
        if not item_pid:
            continue
        if item_pid == pid:
            return False
        if item_pid == own_pid or (item_pid == parent_pid and name.casefold() == executable):
            continue  # Only the current runner and its single-file bootloader are unrelated to old private paths.
        if name.casefold() in names:
            return False
    return True


def _receipt(info):
    return f"{_PROOF}\n{info.st_dev:x}:{info.st_ino:x}\n".encode("ascii")


def _write_retired(path, info):
    with (path / _RETIRED).open("xb") as handle:
        handle.write(_receipt(info))


def _remove_profile(path, original, discovered, deadline):
    if identity(checked_stat(path)) != identity(original):
        return
    marker = path / _RETIRED
    receipt = _receipt(original)
    if _read_signal(marker, len(receipt)) != receipt:
        return
    # Delete only inventoried entries; a newly appearing file leaves its parent in place.
    for item, before in reversed(discovered):
        if item == marker:
            continue
        if time.monotonic() >= deadline:
            return
        current = checked_stat(item)
        if (current.st_mode, current.st_dev, current.st_ino) != (before.st_mode, before.st_dev, before.st_ino):
            return
        if stat.S_ISDIR(before.st_mode):
            item.rmdir()
        elif identity(current) == identity(before):
            item.unlink()
        else:
            return
    marker.unlink()
    try:
        path.rmdir()
    except OSError:
        current = _managed_directory(path)
        if _receipt(current) == receipt:
            _write_retired(path, current)


def retire_window(path, root):
    """Only called after the associated Windows job is confirmed to have no processes."""
    if path.parent != root or not _WINDOW.fullmatch(path.name):
        return
    try:
        path = local_path(path)
        _managed_directory(path.parent)
        info = _managed_directory(path)
        _write_retired(path, info)
        before = checked_stat(path)
        deadline = time.monotonic() + 0.2
        layout = _bounded_layout(path, deadline)
        if layout is not None:
            _remove_profile(path, before, layout[1], deadline)
    except (AppError, OSError):
        pass  # A retained marker lets a later launch retry after locks are released.


def collect_stale(root):
    """A bounded startup pass. Leave active, linked, unknown or inaccessible profiles alone."""
    deadline = time.monotonic() + 0.75
    now = time.time()
    try:
        root = local_path(root)
        _managed_directory(root)
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries):
                if index >= _MAX_CANDIDATES or time.monotonic() >= deadline:
                    break
                if not _WINDOW.fullmatch(entry.name):
                    continue
                try:
                    path = Path(entry.path)
                    info = _managed_directory(path)
                    age = now - info.st_mtime
                    if age < _RETIRED_AGE:
                        continue
                    layout = _bounded_layout(path, deadline)
                    if layout is None or identity(checked_stat(path)) != identity(info):
                        continue
                    direct, discovered = layout
                    if _RETIRED not in direct:
                        if age < _ORPHAN_AGE:
                            continue
                        pid = _legacy_profile_pid(path, direct)
                        if pid is None or not _confirmed_orphan(pid):
                            continue
                        if identity(checked_stat(path)) != identity(info):
                            continue
                        _write_retired(path, info)
                        info = checked_stat(path)
                    if time.monotonic() < deadline:
                        _remove_profile(path, info, discovered, deadline)
                except (AppError, OSError):
                    continue
    except (AppError, OSError):
        pass
