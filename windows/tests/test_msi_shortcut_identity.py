from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
import warnings

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows Installer")
def test_msi_keeps_start_shortcut_icon_and_matches_runtime_identity(tmp_path, monkeypatch):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        msilib = pytest.importorskip("msilib")
    from PIL import Image
    from gaojiling.version import BUNDLE_ID

    script_path = Path(__file__).resolve().parents[1] / "package_msi.py"
    spec = spec_from_file_location("gaojiling_test_msi_package", script_path)
    packaging = module_from_spec(spec)
    spec.loader.exec_module(packaging)

    # Exercise the real MSI writer with a fixture payload instead of launching an installer.
    executable = tmp_path / "GaoJiLing.exe"
    executable.write_bytes(b"isolated MSI payload")
    monkeypatch.setattr(packaging, "file_version", lambda _: (f"{packaging.PRODUCT_VERSION}.0", "1033"))
    Image.new("RGBA", (32, 32), (0, 0, 0, 255)).save(tmp_path / "AppIcon.ico")
    candidate = tmp_path / "candidate.msi"
    packaging.package(candidate, [(executable, "GAOJL.EXE")], tmp_path / "msi")

    database = msilib.OpenDatabase(str(candidate), msilib.MSIDBOPEN_READONLY)
    view = database.OpenView("SELECT `Shortcut_`, `PropertyKey`, `PropVariantValue` FROM `MsiShortcutProperty`")
    view.Execute(None)
    row = view.Fetch()
    assert (row.GetString(1), row.GetString(2), row.GetString(3)) == ("MainShortcut", "System.AppUserModel.ID", BUNDLE_ID)
    assert view.Fetch() is None
    view.Close()

    view = database.OpenView("SELECT `Target`, `Icon_` FROM `Shortcut` WHERE `Shortcut` = 'MainShortcut'")
    view.Execute(None)
    row = view.Fetch()
    assert (row.GetString(1), row.GetString(2)) == ("[#File1]", "GaoJiLingIcon.ico")
    view.Close()

    view = database.OpenView("SELECT `Action`, `Condition`, `Sequence` FROM `InstallExecuteSequence`")
    view.Execute(None)
    sequence = {}
    while row := view.Fetch():
        sequence[row.GetString(1)] = (row.GetString(2), row.GetInteger(3))
    view.Close()
    assert sequence["FindRelatedProducts"][1] < sequence["SetUpgradeInstallLocation"][1] < sequence["CostFinalize"][1]
    assert sequence["CostFinalize"][1] < sequence["CheckUpgradeInstallLocation"][1] < sequence["InstallInitialize"][1]
    assert sequence["PublishProduct"][1] < sequence["InstallExecute"][1] < sequence["RemoveExistingProducts"][1] < sequence["InstallFinalize"][1]
    assert sequence["RemoveExistingProducts"][0] == sequence["InstallExecute"][0] == "GAOOLDVERSION"
    assert sequence["InstallValidate"][1] < sequence["UninstallOwnedStartup"][1] < sequence["RemoveRegistryValues"][1]
    assert sequence["UninstallOwnedStartup"][0] == 'Installed AND REMOVE="ALL" AND NOT UPGRADINGPRODUCTCODE AND NOT GAOISOLATED'

    view = database.OpenView("SELECT `Root`, `Key`, `Name`, `Type` FROM `RegLocator` WHERE `Signature_` = 'GaoPreviousInstallDir'")
    view.Execute(None)
    row = view.Fetch()
    assert (row.GetInteger(1), row.GetString(2), row.GetString(3), row.GetInteger(4)) == (
        1, "Software\\GaoSeries\\" + BUNDLE_ID, "InstallDirectory", 18,
    )
    view.Close()

    view = database.OpenView("SELECT `Type`, `Source`, `Target` FROM `CustomAction` WHERE `Action` = 'UninstallOwnedStartup'")
    view.Execute(None)
    row = view.Fetch()
    assert (row.GetInteger(1), row.GetString(2), row.GetString(3)) == (
        18 | 0x400 | 0x40, "File1", "--installer-remove-owned-startup",
    )
    view.Close()

    view = database.OpenView("SELECT `FileKey` FROM `RemoveFile`")
    view.Execute(None)
    assert view.Fetch() is None
    view.Close()


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows file handles")
def test_installer_removes_only_its_verified_startup_link(tmp_path, monkeypatch):
    from gaojiling.autostart import Startup, installer_remove_owned_startup

    executable = tmp_path / "GaoJiLing.exe"
    executable.write_bytes(b"isolated installer executable")
    target = tmp_path / "Foreign.exe"
    arguments = "--startup"

    def read_link(path, _executable, operation):
        assert path.parent == tmp_path and operation == "read"
        return f"{target}\n{arguments}"

    startup = Startup(executable, tmp_path, link_command=read_link)
    startup.link.write_bytes(b"synthetic test shortcut")
    monkeypatch.setattr(Startup, "for_launch", classmethod(lambda _cls, default_data: startup))
    assert installer_remove_owned_startup() == 0
    assert startup.link.read_bytes() == b"synthetic test shortcut"

    target = executable
    arguments = "--startup --other-data"
    assert installer_remove_owned_startup() == 0
    assert startup.link.read_bytes() == b"synthetic test shortcut"

    arguments = "--startup"
    assert installer_remove_owned_startup() == 0
    assert not startup.link.exists()
    assert installer_remove_owned_startup() == 0
    assert executable.read_bytes() == b"isolated installer executable"
