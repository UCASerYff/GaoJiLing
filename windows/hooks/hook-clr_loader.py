"""Match the .NET Framework loader to the x64 Windows host."""

from pathlib import Path

from PyInstaller.utils.hooks import get_package_paths


_, package_path = get_package_paths("clr_loader")
native = "ffi/dlls/amd64"
binaries = [(str(Path(package_path) / native / "ClrLoader.dll"), "clr_loader/" + native)]
