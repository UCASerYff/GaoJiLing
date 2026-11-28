import ctypes as c
from importlib import import_module
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from gaojiling import appwindow


@pytest.mark.parametrize(("status", "text", "expected"), [
    (0, "158.0.4370.45", "158.0.4370.45"),
    (-2147024894, "stray allocation", None),
    (0, None, None),
    (0, " ", None),
])
def test_version_probe_uses_exact_loader_and_frees_its_result(tmp_path, monkeypatch, status, text, expected):
    loader = tmp_path / appwindow.WEBVIEW2_LOADER
    allocation = c.create_unicode_buffer(text) if text is not None else None

    def query(folder, output):
        assert folder is None
        if allocation is not None:
            c.cast(output, c.POINTER(c.c_void_p)).contents.value = c.addressof(allocation)
        return status

    probe = Mock(side_effect=query)
    release = Mock()
    work = Mock(side_effect=[SimpleNamespace(GetAvailableCoreWebView2BrowserVersionString=probe),
                             SimpleNamespace(CoTaskMemFree=release)])
    monkeypatch.setattr(c, "WinDLL", work, raising=False)

    assert appwindow._installed_version(loader) == expected
    assert work.call_args_list[0].args == (str(loader),)
    assert work.call_args_list[1].args == ("ole32.dll",)
    assert work.call_args_list[1].kwargs == {"winmode": 0x00000800}
    assert probe.restype is c.c_long
    if allocation is not None:
        assert release.call_count == 1 and release.call_args.args[0].value == c.addressof(allocation)
    else:
        release.assert_not_called()


@pytest.mark.parametrize("renderer", ["edgechromium", "mshtml", None])
def test_preflight_blocks_mshtml_before_backend_selection(tmp_path, monkeypatch, renderer):
    loader = tmp_path / appwindow.WEBVIEW2_LOADER
    monkeypatch.setattr(appwindow, "_webview2_loader", lambda: loader)
    monkeypatch.setattr(appwindow, "_installed_version", lambda path: "158.0.4370.45" if path == loader else None)

    webview = ModuleType("webview")
    webview.__path__ = []
    webview.util = ModuleType("webview.util")
    original = webview.util.interop_dll_path = lambda name: "sdk/" + name
    guilib = ModuleType("webview.guilib")
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setitem(sys.modules, "webview.guilib", guilib)
    monkeypatch.setitem(sys.modules, "webview.platforms.mshtml", ModuleType("webview.platforms.mshtml"))

    def initialize(backend):
        assert backend == "edgechromium"
        for platform in ("win-arm64", "win-x64", "win-x86"):
            assert webview.util.interop_dll_path(platform) == str(loader.parent)
        assert webview.util.interop_dll_path("Microsoft.Web.WebView2.Core.dll") == "sdk/Microsoft.Web.WebView2.Core.dll"
        if renderer is None:
            import_module("webview.platforms.mshtml")  # simulates pywebview's import-time fallback
        return SimpleNamespace(renderer=renderer)

    guilib.initialize = Mock(side_effect=initialize)
    result = appwindow._initialize_webview2()

    assert result is (webview if renderer == "edgechromium" else None)
    assert sys.modules["webview.platforms.mshtml"] is None
    assert webview.util.interop_dll_path is original
    guilib.initialize.assert_called_once_with("edgechromium")


def test_missing_runtime_keeps_gui_backend_uninitialized(tmp_path, monkeypatch):
    loader = tmp_path / appwindow.WEBVIEW2_LOADER
    monkeypatch.setattr(appwindow, "_webview2_loader", lambda: loader)
    monkeypatch.setattr(appwindow, "_installed_version", lambda _: None)
    original = ModuleType("webview.platforms.mshtml")
    monkeypatch.setitem(sys.modules, "webview.platforms.mshtml", original)

    assert appwindow._initialize_webview2() is None
    assert sys.modules["webview.platforms.mshtml"] is original
