"""Bounded fetch of the separately signed public App Store catalog."""

import re
import threading
import time
from collections.abc import Callable

import httpx

from .app_catalog import CAP, AppCatalog

CATALOG_URL = re.compile(r"https://[a-z0-9]{20}\.supabase\.co/functions/v1/discovery-app-catalog")


class CatalogWire:
    def __init__(self, url: str, catalog: AppCatalog, transport: httpx.BaseTransport | None = None):
        if not CATALOG_URL.fullmatch(url):
            raise ValueError("Use the exact HTTPS Supabase catalog function URL.")
        self.url = url
        self.catalog = catalog
        self.transport = transport
        self.next_attempt = 0.0
        self.epoch_tag: str | None = None
        self.lock = threading.Lock()

    def refresh(self, authorized: Callable[[], bool]) -> bool:
        if self.next_attempt > time.monotonic() or not self.lock.acquire(blocking=False):
            return False
        try:
            self.next_attempt = time.monotonic() + 14_400
            if not authorized():
                return False
            headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
            if self.epoch_tag:
                headers["If-None-Match"] = self.epoch_tag
            with (
                httpx.Client(
                    timeout=5,
                    transport=self.transport,
                    trust_env=False,
                    follow_redirects=False,
                ) as client,
                client.stream("GET", self.url, headers=headers) as response,
            ):
                if response.status_code == 304:
                    return False
                if (
                    response.status_code != 200
                    or response.headers.get("content-encoding", "identity") != "identity"
                ):
                    return False
                data = bytearray()
                deadline = time.monotonic() + 10
                for chunk in response.iter_bytes(4096):
                    if len(data) + len(chunk) > CAP or time.monotonic() >= deadline:
                        return False
                    data.extend(chunk)
                if not self.catalog.accept(bytes(data)):
                    return False
                tag = response.headers.get("etag", "")
                self.epoch_tag = tag if re.fullmatch(r'"[a-f0-9]{64}"', tag) else None
                return True
        except OSError, httpx.HTTPError:
            return False
        finally:
            self.lock.release()
