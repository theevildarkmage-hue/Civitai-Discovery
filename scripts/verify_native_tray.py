"""Exercise the actual notification backend from a separately installed Windows wheel."""

import faulthandler
import inspect
import socket
import sys
import threading
import time
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import httpx
from discovery_core.main import LocalServices, build_local_server
from discovery_core.network import NetworkPolicy
from discovery_core.windows_tray import TrayServer


def await_value(read: Any) -> Any:
    deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        if result := read():
            return result
        time.sleep(0.02)
    raise RuntimeError("The owned native tray event did not arrive.")


def main() -> None:
    assert sys.platform == "win32"
    assert "site-packages" in Path(inspect.getfile(TrayServer)).parts
    native = import_module("pystray._util.win32")
    faulthandler.dump_traceback_later(25, exit=True)
    try:
        with TemporaryDirectory(prefix="discovery-tray-") as data, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            root = Path(data)
            services = LocalServices.from_root(root, NetworkPolicy.loopback(port))
            server = build_local_server(services, port, windows_tray=True)
            assert isinstance(server, TrayServer)
            url = f"http://127.0.0.1:{port}"
            runner = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
            runner.start()
            try:

                def visible() -> Any:
                    tray = server.tray_icon
                    return tray.icon if tray is not None and tray.ready else None

                icon = await_value(visible)
                handle = icon._hwnd
                assert handle and icon.visible
                with httpx.Client(base_url=url, timeout=3, trust_env=False) as request:
                    assert request.get("/healthz").status_code == 200

                with patch("webbrowser.open", return_value=True) as opened:
                    native.PostMessage(handle, native.WM_NOTIFY, 0, native.WM_LBUTTONUP)
                    await_value(lambda: opened.call_count)
                    opened.assert_called_once_with(url, new=1)

                # The actual Windows loop receives the tray notification and invokes the
                # second native menu callback. Select Exit without moving the user's pointer.
                with patch.object(native, "TrackPopupMenuEx", return_value=2) as menu:
                    native.PostMessage(handle, native.WM_NOTIFY, 0, native.WM_RBUTTONUP)
                    await_value(lambda: menu.call_count)
                    runner.join(8)
                assert not runner.is_alive()
                icon._thread.join(3)
                assert not icon._thread.is_alive()
                assert server.tray_icon is None and handle not in icon._HWND_TO_ICON
            finally:
                server.request_exit()
                runner.join(8)
            print(
                "Installed Windows wheel: native tray Open, Exit, listener and icon cleanup passed."
            )
    finally:
        faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    main()
