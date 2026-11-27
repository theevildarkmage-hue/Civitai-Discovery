# ADR-0048 · Keep Windows tray controls on the owned runtime

Status: accepted for the local lifecycle candidate.

The pinned v3 application offered Open and Exit via the Windows notification area, without depending on the tray on other systems. Keep the same two actions and use its optional notification backend rather than adding a separate persistent launcher or a network shutdown service. The existing Python wheel can supply Windows-only dependencies through an explicit extra. See the [Python packaging specification](https://packaging.python.org/en/latest/specifications/pyproject-toml/) and [notification backend documentation](https://pystray.readthedocs.io/en/latest/usage.html).

The installed loopback process owns the icon. It registers the icon only after the actual server is listening. Open uses the fixed local address without sharing credentials. Exit asks the owned Uvicorn instance to shut down normally. Shutdown removes the icon, including when the server retires it during registration. No tray dependency starts in headless, remote or Recovery operation. Backend errors do not prevent the local server from running.

In the browser, only the authenticated owner on the loopback listener can request the same graceful shutdown after exact origin and confirmation checks. Remote proxy, direct TLS and Recovery contexts cannot close the server. Unsaved local Settings drafts are not written. Collection and storage retain their existing shutdown ownership.

The installed Windows wheel was exercised with `scripts/verify_native_tray.py`. It delivered notifications through the real native callback window and exercised Open and the Exit menu callback without moving the pointer or opening the user's browser. The smoke verifies the exact local address, server shutdown and native icon registration removal. The built-browser gate remains separate.
