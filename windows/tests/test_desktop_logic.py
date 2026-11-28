import json
import os
from pathlib import Path
from queue import SimpleQueue
from types import SimpleNamespace

import pytest

from gaojiling.autostart import Startup
from gaojiling.errors import AppError


@pytest.mark.skipif(os.name != "nt", reason="Win32 desktop polling")
def test_disabled_trigger_idles_without_cursor_but_panel_resumes_fast_poll(monkeypatch):
    from gaojiling import desktop

    host = desktop.Desktop.__new__(desktop.Desktop)
    host.service = SimpleNamespace(store=SimpleNamespace(settings={"edgeEnabled": False}))
    host.commands = SimpleQueue()
    host.stopping = False
    host.panel_open = False
    host.strip_down = host.panel_down = None
    host.strip_rect, host.strip_hwnd = (1, 2, 3, 4), 21
    host.strip_hovered_since = 10
    work = []
    host._process_mouse = lambda: work.append("queued mouse")
    host._refresh_shell = lambda _now: work.append("shell refresh")
    host.root = SimpleNamespace(after=lambda delay, _: work.append(delay))
    host.commands.put(lambda: work.append("command"))
    monkeypatch.setattr(desktop.win, "show_window", lambda hwnd, mode: work.append((hwnd, mode)))
    monkeypatch.setattr(desktop.win, "cursor", lambda: pytest.fail("cursor read with no pointer work"))

    host._tick()
    assert work == ["command", "queued mouse", "shell refresh", (21, desktop.win.SW_HIDE), 150]
    assert host.strip_rect is None and host.strip_hovered_since is None

    host.panel_open = True  # The tray / global hotkey can still open it while the trigger is disabled.
    host.esc_down = False
    host.bridge = None
    host._inside_panel = lambda point: point == (4, 5)
    host.collapse = SimpleNamespace(should_collapse=lambda _now, inside, *_: not inside)
    host._render_panel = lambda: work.append("render panel")
    monkeypatch.setattr(desktop.win, "cursor", lambda: (4, 5))
    monkeypatch.setattr(desktop.win, "pressed_buttons", lambda: 0)
    monkeypatch.setattr(desktop.win, "get_key", lambda _: 0)
    work.clear()
    host._tick()
    assert work == ["queued mouse", "shell refresh", "render panel", 33]


@pytest.mark.skipif(os.name != "nt", reason="Win32 work area refresh")
def test_unsaved_strip_position_refreshes_named_display_work_area(monkeypatch):
    from gaojiling import desktop

    host = desktop.Desktop.__new__(desktop.Desktop)
    panel = {"displayId": "", "verticalRatio": 0.5, "horizontalRatio": None}
    host.service = SimpleNamespace(store=SimpleNamespace(settings={"edge": "right"}, panel=panel))
    host.home_display = host.strip_monitor = host.strip_monitor_target = None
    host.strip_rect = None
    host.next_monitor_refresh = 0
    before = ("home", (0, 0), {"x": 0, "y": 0, "width": 800, "height": 600}, 1)
    after = ("home", (0, 0), {"x": 0, "y": 0, "width": 650, "height": 620}, 1.5)
    other = ("other", (900, 0), {"x": 0, "y": 0, "width": 900, "height": 550}, 1)
    known = {"home": before}
    monkeypatch.setattr(desktop.win, "named_monitor", known.get)
    monkeypatch.setattr(desktop.win, "current_monitor", lambda point: before if point[0] == 1 else other)
    host._close_panel = lambda: None

    monitor, frame = host._strip_location((1, 2))
    assert (monitor, frame["x"]) == (before, 780)
    known["home"] = after
    assert host._strip_location((901, 2))[0] == before
    host._display_changed()
    monitor, frame = host._strip_location((901, 2))
    assert (monitor, frame["x"]) == (after, 630)
    del known["home"]
    host._display_changed()
    assert host._strip_location((901, 2))[0] == other
    assert host.home_display == "other"


def test_startup_uses_only_its_shortcut_and_reports_windows_policy(tmp_path, monkeypatch):
    executable = (tmp_path / "GaoJiLing.exe").resolve()
    startup_directory = tmp_path / "isolated-startup"
    startup_directory.mkdir()

    def link_command(link: Path, target: Path, operation: str):
        if operation == "write":
            link.write_text(json.dumps([str(target), "--startup"]), encoding="utf-8")
        else:
            return "\n".join(json.loads(link.read_text(encoding="utf-8")))

    startup = Startup(executable, startup_directory, link_command)
    monkeypatch.setattr(startup, "_approved", lambda: None)
    assert startup.status() == {"available": True, "enabled": False, "registered": False, "reason": None}
    startup.set_enabled(True)
    assert startup.status()["enabled"] is True
    monkeypatch.setattr(startup, "_approved", lambda: False)
    assert startup.status()["registered"] is True and startup.status()["enabled"] is False
    startup.set_enabled(False)
    assert not list(startup_directory.iterdir())

    foreign = json.dumps([str(tmp_path / "OtherApp.exe"), "--startup"])
    startup.link.write_text(foreign, encoding="utf-8")
    for requested in (True, False):
        with pytest.raises(AppError, match="归属未确认"):
            startup.set_enabled(requested)
        assert startup.link.read_text(encoding="utf-8") == foreign


def test_floating_rounding_hit_and_content_height():
    pytest.importorskip("tkinter")
    from gaojiling.floating import PANEL_RADIUS, WIDTH, content_height, panel_layout, rounded_contains

    area = (100, 100, WIDTH, 470)
    assert not rounded_contains(area, (101, 101), PANEL_RADIUS)
    assert rounded_contains(area, (100, 125), PANEL_RADIUS)
    assert rounded_contains(area, (200, 100), PANEL_RADIUS)
    assert not rounded_contains(area, (100 + WIDTH, 200), PANEL_RADIUS)
    sample = {"processes": [{"cpuPercent": 6.7}, {"cpuPercent": 1.3}, {"cpuPercent": 0}]}
    standard = content_height(sample, {"showSensors": False}, None)
    full = panel_layout(WIDTH, sample, {"showSensors": True}, {"name": "fixture"})
    assert full.cpu.right < full.memory.x and full.cpu.y == full.memory.y
    assert full.network[0].right < full.network[1].x and full.network[0].y == full.network[1].y
    assert full.apps.bottom < full.sensors.y < full.task.y < full.height
    assert standard == full.apps.bottom + full.apps.x
    narrow = panel_layout(235, sample, {"showSensors": True}, {"name": "fixture"})
    assert narrow.cpu.bottom < narrow.memory.y < narrow.network[0].y
    assert narrow.network[0].bottom < narrow.network[1].y < narrow.apps.y
    assert narrow.sensors.bottom < narrow.task.y and narrow.height > full.height


def test_floating_reports_zero_and_missing_measurements_separately():
    pytest.importorskip("tkinter")
    from gaojiling.floating import get_processes, memory_percent, panel_status, process_cpu

    sample = {"memoryUsed": 8, "memoryTotal": 32, "timestamp": 100,
              "processes": [{"cpuPercent": 99, "cpuAvailable": False}, {"cpuPercent": 6.7},
                            {"cpuPercent": None}, {"cpuPercent": 0}]}
    assert [process_cpu(item) for item in get_processes(sample)] == [6.7, 0, None]
    assert memory_percent(sample) == 25
    assert memory_percent({"memoryUsed": 0, "memoryTotal": 32}) == 0
    assert memory_percent({"memoryTotal": 32}) is None
    assert panel_status({}, False, False, 100)[0] == "等待采样"
    assert panel_status(sample, False, False, 115)[0] == "实时监控"
    assert panel_status(sample, False, False, 116)[0] == "读数过期"
    assert panel_status(sample, True, False, 116)[0] == "已暂停"
    assert panel_status(sample, True, True, 116)[0] == "处理资料中"


def test_floating_footer_requires_same_enabled_button_at_150_percent():
    pytest.importorskip("tkinter")
    from gaojiling.floating import PanelContent, footer_layout

    panel = PanelContent.__new__(PanelContent)
    panel.width, panel.scale = 265, 1.5
    panel.footer_state = ({}, False, False)
    actions = []
    panel.on_pause = lambda: actions.append("pause")
    panel.on_open = lambda: actions.append("open")
    pause, main = footer_layout(panel.width)
    assert pause.right < main.x

    def event(box):
        return SimpleNamespace(x=round((box.x + 5) * panel.scale), y=round((box.y + 5) * panel.scale))

    panel._footer_press(event(pause))
    panel._footer_release(event(main))
    assert actions == []
    panel._footer_press(event(main))
    panel._footer_release(event(main))
    assert actions == ["open"]
    panel.footer_state = ({}, False, True)
    panel._footer_press(event(pause))
    panel._footer_release(event(pause))
    assert actions == ["open"]


@pytest.mark.skipif(os.name != "nt", reason="Win32 notification area")
def test_tray_reuses_its_id_after_taskbar_created_and_deletes_once(monkeypatch):
    import ctypes

    from gaojiling import win32 as win

    calls = []
    replies = iter([True, True, False, True, True, False, True, True, True])
    monkeypatch.setattr(win, "load_sized_icon", lambda path, dimensions: 42)
    monkeypatch.setattr(win, "window_dpi", lambda hwnd: 96)
    destroyed = []
    monkeypatch.setattr(win, "destroy_icon", destroyed.append)

    def notify(command, pointer):
        data = ctypes.cast(pointer, ctypes.POINTER(win.NotifyData)).contents
        calls.append((command, data.hwnd, data.id))
        return next(replies)

    monkeypatch.setattr(win, "notify_icon", notify)
    tray = win.Tray(23, None)
    assert tray.available and tray.version4
    assert tray.register()
    tray.tooltip("fixture")
    assert not tray.available and not tray.version4
    assert tray.register()
    tray.close()
    tray.close()
    assert not tray.register()
    assert [action for action, _, _ in calls] == [0, 4, 0, 1, 4, 1, 0, 4, 2]
    assert {(hwnd, icon_id) for _, hwnd, icon_id in calls} == {(23, win.NOTIFY_ID)}
    assert destroyed == [42]


@pytest.mark.skipif(os.name != "nt", reason="Win32 notification area")
def test_tray_reselects_primary_taskbar_dpi_on_refresh_and_recovery(monkeypatch):
    import ctypes

    from gaojiling import win32 as win

    dpi = 120
    calls = []
    destroyed = []

    def read_dpi(hwnd):
        assert hwnd == 91
        return dpi

    def notify(command, pointer):
        data = ctypes.cast(pointer, ctypes.POINTER(win.NotifyData)).contents
        assert (data.hwnd, data.id) == (23, win.NOTIFY_ID)
        calls.append((command, data.icon))
        return True

    monkeypatch.setattr(win, "find_window", lambda title, name: 91)
    monkeypatch.setattr(win, "window_dpi", read_dpi)
    monkeypatch.setattr(win, "load_sized_icon", lambda path, dimensions: dimensions[0] * 100)
    monkeypatch.setattr(win, "destroy_icon", destroyed.append)
    monkeypatch.setattr(win, "notify_icon", notify)

    tray = win.Tray(23, "fixture.ico")
    tray.refresh_dpi()
    dpi = 168
    tray.refresh_dpi()
    dpi = 192
    assert tray.register()  # TaskbarCreated goes through the same registration route.
    tray.close()

    assert calls == [(0, 2000), (4, 2000), (0, 2800), (4, 2800), (0, 3200), (4, 3200), (2, None)]
    assert destroyed == [2000, 2800, 3200]


@pytest.mark.skipif(os.name != "nt", reason="Win32 window icons")
def test_owned_edge_window_restores_dpi_frames_after_favicon_replaces_an_icon(monkeypatch):
    import ctypes

    from gaojiling import win32 as win

    selected = {}
    requests = []
    installed = []
    dpi = 144

    def send(hwnd, message, kind, value, flags, timeout, reply):
        assert hwnd == 27
        requests.append(message)
        if message == win.WM_GETICON:
            assert value == dpi
            ctypes.cast(reply, ctypes.POINTER(ctypes.c_size_t)).contents.value = selected[kind]
        else:
            assert message == win.WM_SETICON
            selected[kind] = value
            installed.append((kind, value))
        return True

    monkeypatch.setattr(win, "window_dpi", lambda hwnd: dpi)
    monkeypatch.setattr(win, "load_sized_icon", lambda path, dimensions: dimensions[0] * 100)
    monkeypatch.setattr(win, "send_message_timeout", send)
    destroyed = []
    monkeypatch.setattr(win, "destroy_icon", destroyed.append)
    icons = win.WindowIcons("fixture.ico", browser_owned=True)
    icons.update(27, 1)
    selected[1] = 80  # Edge supplied its own icon after the initial window setup.
    icons.update(27, 2)
    assert requests == [win.WM_SETICON] * 2
    icons.update(27, 3)
    icons.update(27, 5)
    count = len(requests)
    icons.update(27, 14)
    assert len(requests) == count
    dpi = 192
    icons.update(27, 15)
    icons.close()

    assert installed == [(0, 2400), (1, 4800), (1, 4800), (0, 3200), (1, 6400)]
    assert destroyed == [2400, 4800, 3200, 6400]
