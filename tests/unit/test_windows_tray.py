from collections.abc import Callable

from discovery_core.windows_tray import RunningTray, TrayIcon


class Icon:
    def __init__(self) -> None:
        self.visible = False
        self.stops = 0

    def run_detached(self, setup: Callable[[TrayIcon], None]) -> None:
        setup(self)

    def stop(self) -> None:
        self.stops += 1


def test_tray_can_close_before_native_setup_completes() -> None:
    icon = Icon()
    tray = RunningTray(icon)
    tray.stop()
    tray.show(icon)
    tray.stop()
    assert not icon.visible
    assert icon.stops == 1


def test_visible_tray_removes_owned_icon_once() -> None:
    icon = Icon()
    tray = RunningTray(icon)
    icon.run_detached(tray.show)
    assert icon.visible
    tray.stop()
    tray.stop()
    assert icon.stops == 1
