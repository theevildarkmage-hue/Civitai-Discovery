"""Optional notification-area controls for the actual local server."""

import logging
import socket
import webbrowser
from collections.abc import Callable
from importlib import import_module
from threading import Lock
from typing import Protocol

import uvicorn

from .managed_readiness import ReadyServer

LOG = logging.getLogger("uvicorn.error")


class TrayIcon(Protocol):
    visible: bool

    def run_detached(self, setup: Callable[[TrayIcon], None]) -> None: ...

    def stop(self) -> None: ...


class RunningTray:
    def __init__(self, icon: TrayIcon) -> None:
        self.icon = icon
        self.lock = Lock()
        self.ready = False
        self.closed = False

    def show(self, icon: TrayIcon) -> None:
        with self.lock:
            if not self.closed:
                try:
                    icon.visible = True
                except Exception:
                    LOG.warning("Windows notification area could not show the local app.")
                else:
                    self.ready = True
                    return
        # The server may have exited while Windows was still registering the icon.
        icon.stop()

    def stop(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
            ready = self.ready
        if ready:
            self.icon.stop()


def start_icon(url: str, request_exit: Callable[[], None]) -> RunningTray:
    # Imported only by the optional Windows launcher, never by headless or LAN runs.
    backend = import_module("pystray")
    image = import_module("PIL.Image").new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = import_module("PIL.ImageDraw").Draw(image)
    draw.rounded_rectangle((1, 1, 62, 62), 13, fill="#552097", outline="#d5a7ff", width=3)
    for y in (15, 36):
        for x in (15, 36):
            draw.rounded_rectangle((x, y, x + 13, y + 13), 3, outline="white", width=3)

    def open_app(_icon: object, _item: object) -> None:
        webbrowser.open(url, new=1)

    def close_app(_icon: object, _item: object) -> None:
        request_exit()

    icon: TrayIcon = backend.Icon(
        "CivitaiDiscovery",
        image,
        "Civitai Discovery",
        backend.Menu(
            backend.MenuItem("Open Civitai Discovery", open_app, default=True),
            backend.MenuItem("Exit", close_app),
        ),
    )
    tray = RunningTray(icon)
    icon.run_detached(setup=tray.show)
    return tray


class TrayServer(ReadyServer):
    def __init__(self, config: uvicorn.Config, url: str) -> None:
        super().__init__(config)
        self.tray_url = url
        self.tray_icon: RunningTray | None = None

    def request_exit(self) -> None:
        self.should_exit = True

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets)
        if self.started and not self.should_exit:
            try:
                self.tray_icon = start_icon(self.tray_url, self.request_exit)
            except Exception:
                LOG.warning(
                    "Windows notification area is unavailable. The local server is running."
                )

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            await super().shutdown(sockets)
        finally:
            icon, self.tray_icon = self.tray_icon, None
            if icon is not None:
                try:
                    icon.stop()
                except Exception:
                    LOG.warning("Windows notification-area shutdown was unavailable.")
