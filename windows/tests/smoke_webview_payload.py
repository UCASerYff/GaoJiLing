"""Check the frozen Windows renderer modules and native loaders."""

import argparse
from pathlib import Path

import pefile
from PyInstaller.archive.readers import CArchiveReader


WEBVIEW_LOADER = "webview/lib/runtimes/win-x64/native/webview2loader.dll"
CLR_LOADER = "clr_loader/ffi/dlls/amd64/clrloader.dll"
PYTHON_RUNTIME = "pythonnet/runtime/python.runtime.dll"
WEBVIEW_LIBRARIES = {
    WEBVIEW_LOADER,
    "webview/lib/microsoft.web.webview2.core.dll",
    "webview/lib/microsoft.web.webview2.winforms.dll",
}
WINDOWS_BACKENDS = {"webview.platforms.winforms", "webview.platforms.edgechromium"}


def inventory(path):
    archive = CArchiveReader(str(path.resolve(strict=True)))
    names = {name.replace("\\", "/").casefold(): name for name in archive.toc}
    modules = set(archive.open_embedded_archive("PYZ.pyz").toc)
    return archive, names, modules


def check_renderer(gui, cli):
    archive, files, modules = inventory(gui)
    backends = {name for name in modules if name.startswith("webview.platforms.")}
    assert backends == WINDOWS_BACKENDS, f"Unexpected frozen GUI backends: {sorted(backends)}"
    libraries = {name for name in files if name.startswith("webview/lib/")}
    assert libraries == WEBVIEW_LIBRARIES, f"Unexpected frozen WebView libraries: {sorted(libraries)}"
    loaders = {name for name in files if name.rsplit("/", 1)[-1] in {"webview2loader.dll", "clrloader.dll"}}
    assert loaders == {WEBVIEW_LOADER, CLR_LOADER}, f"Unexpected loader paths: {sorted(loaders)}"
    assert {name for name in files if name.endswith("/python.runtime.dll")} == {PYTHON_RUNTIME}
    assert not any("webbrowserinterop" in name or "mshtml" in name for name in files)
    for loader in loaders:
        with pefile.PE(data=archive.extract(files[loader]), fast_load=True) as image:
            assert image.FILE_HEADER.Machine == 0x8664, f"{loader} is not an AMD64 executable"
    print(f"{gui.name}: only WinForms/Edge Chromium backends, matching AMD64 WebView2 and CLR loaders.")

    _, cli_files, cli_modules = inventory(cli)
    assert not any(name == "webview" or name.startswith("webview.") for name in cli_modules)
    assert not any(name.startswith(("webview/", "clr_loader/", "pythonnet/"))
                   or name.rsplit("/", 1)[-1] in {"webview2loader.dll", "clrloader.dll"}
                   for name in cli_files), "The CLI contains native renderer baggage"
    print(f"{cli.name}: no embedded browser backend or native WebView2/CLR loader.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gui", type=Path)
    parser.add_argument("cli", type=Path)
    args = parser.parse_args()
    check_renderer(args.gui, args.cli)
