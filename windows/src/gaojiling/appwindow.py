"""Independent native WinForms windows backed by the installed WebView2 Runtime."""

from __future__ import annotations

import ctypes as c
from importlib.util import find_spec
import os
import sys
from pathlib import Path
import tempfile
from threading import Event
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from gaojiling.resources import asset_root
from gaojiling.version import MARKETING


READY = "gaojiling-view-ready"
PROCESS = "gaojiling-view-process"
NAVIGATION = "gaojiling-view-tab"
CLOSE = "gaojiling-view-close"
CLOSING = "gaojiling-view-closing"
WEBVIEW2_LOADER = Path("lib", "runtimes", "win-x64", "native", "WebView2Loader.dll")
_MSHTML_MODULE = "webview.platforms.mshtml"


def _webview2_loader():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "webview" / WEBVIEW2_LOADER
    spec = find_spec("webview")
    return Path(spec.origin).resolve().parent / WEBVIEW2_LOADER if spec and spec.origin else None


def _installed_version(loader_path):
    """Use the exact bundled SDK loader with Windows' effective runtime policy."""
    try:
        loader = c.WinDLL(str(loader_path))
        probe = loader.GetAvailableCoreWebView2BrowserVersionString
        probe.argtypes = (c.c_wchar_p, c.POINTER(c.c_void_p))
        probe.restype = c.c_long  # signed HRESULT
        release = c.WinDLL("ole32.dll", winmode=0x00000800).CoTaskMemFree  # system DLL only
        release.argtypes = (c.c_void_p,)
        release.restype = None
    except (OSError, AttributeError):
        return None
    version = c.c_void_p()
    try:
        if probe(None, c.byref(version)) < 0 or not version.value:
            return None
        return c.wstring_at(version).strip() or None
    finally:
        if version.value:
            release(version)


def _initialize_webview2():
    """Reject a missing runtime or unexpected renderer before creating any window."""
    try:
        loader_path = _webview2_loader()
        if loader_path is None or not _installed_version(loader_path):
            return None
        # WinForms initializes IE mode during import if its own detection fails.
        # Block that import in this dedicated helper before loading pywebview.
        sys.modules[_MSHTML_MODULE] = None
        import webview
        from webview import util
        from webview.guilib import initialize

        original_path = util.interop_dll_path

        def x64_interop_path(name):
            # pywebview 6.1 resolves all three directory names at import even
            # in an x64 process. Only the vetted loader directory is shipped.
            if name in {"win-arm64", "win-x64", "win-x86"}:
                return str(loader_path.parent)
            return original_path(name)

        util.interop_dll_path = x64_interop_path
        try:
            backend = initialize("edgechromium")
        finally:
            util.interop_dll_path = original_path
        return webview if getattr(backend, "renderer", None) == "edgechromium" else None
    except Exception:
        # A failed GUI dependency is handled by the owner's Edge/browser path.
        return None


def run(url: str, signals: Path, dark: bool) -> int:
    if sys.platform != "win32":
        return 2
    try:
        address = urlsplit(url)
        valid = (address.scheme == "http" and address.hostname == "127.0.0.1" and address.port and address.path == "/"
                 and address.username is None and address.password is None and not address.fragment)
    except ValueError:
        return 2
    if not valid or not signals.is_dir():
        return 2
    (signals / PROCESS).write_text(str(os.getpid()), encoding="ascii")
    from gaojiling.win32 import setup_dpi

    setup_dpi()
    webview = _initialize_webview2()
    if webview is None:
        return 3
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.settings["ALLOW_DOWNLOADS"] = False
    preferences = parse_qs(address.query).get("settings") == ["1"]
    title = "搞机灵设置" if preferences else f"搞机灵 V{MARKETING}"
    width, height = (760, 740) if preferences else (1100, 780)
    background = "#1a1d1f" if dark else "#f5f5f1"
    window = webview.create_window(title, url, width=width, height=height, min_size=(480, 440), background_color=background)
    closed = Event()
    window.events.loaded += lambda: (signals / READY).touch()
    window.events.closed += closed.set
    window.events.closing += lambda: (signals / CLOSING).touch()

    def check_commands():
        request = signals / NAVIGATION
        while not closed.wait(0.2):
            if (signals / CLOSE).is_file():
                window.destroy()
                return
            if not preferences:
                continue
            try:
                tab = request.read_text(encoding="ascii").strip()
                request.unlink()
            except (FileNotFoundError, PermissionError):
                continue
            if tab in {"module", "appearance", "data", "about"}:
                query = urlencode({"settings": 1, "tab": tab})
                window.load_url(urlunsplit(address._replace(query=query)))

    icon = asset_root() / "AppIcon.ico"
    with tempfile.TemporaryDirectory(dir=signals, prefix="private-", ignore_cleanup_errors=True) as lifetime:
        profile = str(Path(lifetime) / "WebView2")
        try:
            webview.start(check_commands, gui="edgechromium", private_mode=True,
                          storage_path=profile, icon=str(icon) if icon.is_file() else None)
        except Exception:
            return 3
    return 0
