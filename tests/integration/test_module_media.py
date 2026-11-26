from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.main import LocalServices
from discovery_core.module_media import MAX_FULL, MAX_RANGE, MediaError, MediaRelay
from discovery_core.modules import ModuleRegistry

URL = "https://image.civitai.com/synthetic/sample.webm"
BODY = b"\x1a\x45\xdf\xa3" + b"fixture"


def test_media_range_checks_and_no_credentials() -> None:
    def upstream(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == URL
        assert "authorization" not in request.headers and "cookie" not in request.headers
        assert request.headers["range"] == f"bytes=0-{MAX_RANGE - 1}"
        return httpx.Response(
            206,
            content=BODY,
            headers={
                "Content-Type": "video/webm",
                "Content-Range": f"bytes 0-{len(BODY) - 1}/{len(BODY)}",
            },
        )

    relay = MediaRelay(httpx.MockTransport(upstream))
    result = relay.read("field-notes", URL, "video", "bytes=0-")
    assert result.status == 206 and result.body == BODY
    for invalid in ("bytes=-13", "bytes=10-1", "bytes=0-8,10-15", "invalid"):
        with pytest.raises(MediaError) as error:
            relay.read("field-notes", URL, "video", invalid)
        assert error.value.status == 416
    with pytest.raises(MediaError) as error:
        relay.read("field-notes", "https://elsewhere.invalid/preview", "video", None)
    assert error.value.status == 404


@pytest.mark.parametrize(
    ("response", "status"),
    [
        (httpx.Response(302, headers={"Location": "https://elsewhere.invalid"}), 502),
        (httpx.Response(200, content=b"<html>", headers={"Content-Type": "text/html"}), 415),
        (httpx.Response(200, content=b"not video", headers={"Content-Type": "video/webm"}), 415),
        (
            httpx.Response(
                200, headers={"Content-Type": "video/webm", "Content-Length": str(MAX_FULL + 1)}
            ),
            413,
        ),
        (
            httpx.Response(
                206,
                content=BODY,
                headers={"Content-Type": "video/webm", "Content-Range": "bytes 1-11/20"},
            ),
            502,
        ),
    ],
)
def test_media_rejects_nonconforming_responses(response: httpx.Response, status: int) -> None:
    relay = MediaRelay(httpx.MockTransport(lambda _: response))
    with pytest.raises(MediaError) as error:
        relay.read("field-notes", URL, "video", "bytes=0-")
    assert error.value.status == status


def test_media_rechecks_filters_and_activation_after_network(tmp_path: Path) -> None:
    package = tmp_path / "modules" / "field-notes"
    package.mkdir(parents=True)
    (package / "app.json").write_bytes(Path("modules/field-notes/app.json").read_bytes())
    card = {"id": 17, "creator": "Synthetic", "media_type": "video", "thumbnail": URL}
    calls = 0
    visible = True

    def previews(_: int) -> list[dict[str, object]]:
        return [card.copy()] if visible else []

    def upstream(_: httpx.Request) -> httpx.Response:
        nonlocal calls, visible
        calls += 1
        visible = False
        return httpx.Response(200, content=BODY, headers={"Content-Type": "video/webm"})

    def registry(services: LocalServices) -> ModuleRegistry:
        return ModuleRegistry(tmp_path, services.settings, services.recovery, previews)

    with contextmanager(serve)(
        tmp_path,
        fixtures=True,
        module_factory=registry,
        media=MediaRelay(httpx.MockTransport(upstream)),
    ) as app:
        path = "/api/app-media?app_id=field-notes&artwork=17"
        with httpx.Client(base_url=app.url, trust_env=False) as client:
            assert client.get(path).status_code == 401
            assert client.get(path, headers=app.headers).status_code == 404
            assert calls == 0
            registry_instance = app.services.modules
            assert registry_instance
            permissions = registry_instance.packages["field-notes"].permissions
            assert (
                client.put(
                    "/api/apps",
                    json={"app": "field-notes", "op": "enable", "permissions": permissions},
                    headers={**app.headers, "Origin": app.url},
                ).status_code
                == 200
            )
            assert client.get(path, headers=app.headers).status_code == 404
            assert calls == 1
            assert client.get(path, headers=app.headers).status_code == 404
            assert calls == 1


def test_media_enforces_concurrency_and_per_app_rate() -> None:
    opened = Event()
    continue_read = Event()

    def upstream(_: httpx.Request) -> httpx.Response:
        opened.set()
        assert continue_read.wait(4)
        return httpx.Response(200, content=BODY, headers={"Content-Type": "video/webm"})

    relay = MediaRelay(httpx.MockTransport(upstream))
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(relay.read, "field-notes", URL, "video", None)
        try:
            assert opened.wait(3)
            with pytest.raises(MediaError) as error:
                relay.read("field-notes", URL, "video", None)
            assert error.value.status == 429
        finally:
            continue_read.set()
        assert pending.result(timeout=5).body == BODY
    for _ in range(11):
        assert relay.read("field-notes", URL, "video", None).body == BODY
    with pytest.raises(MediaError) as error:
        relay.read("field-notes", URL, "video", None)
    assert error.value.status == 429
