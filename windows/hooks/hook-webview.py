"""Pack pywebview's JavaScript and Windows x64 WebView2 backend only."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata, get_package_paths


_, package_path = get_package_paths("webview")
package = Path(package_path)
datas = [(path, dest) for path, dest in collect_data_files("webview", subdir="js")
         if Path(path).name != "polyfill.js"]
datas += copy_metadata("pywebview")
binaries = [(str(package / "lib" / name), "webview/lib")
            for name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll")]
native = "lib/runtimes/win-x64/native"
binaries.append((str(package / native / "WebView2Loader.dll"), "webview/" + native))
hiddenimports = ["webview.platforms.winforms", "webview.platforms.edgechromium"]
excludedimports = ["webview.platforms." + name for name in ("android", "cef", "cocoa", "gtk", "mshtml", "qt")]
