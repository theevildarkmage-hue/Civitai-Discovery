from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import httpx
import pytest
from conftest import serve
from discovery_core.main import LocalServices
from discovery_core.module_media import (
    MAX_COVER,
    MAX_FULL,
    MAX_RANGE,
    MediaError,
    MediaRelay,
    generated_photo_cover,
)
from discovery_core.modules import ModuleRegistry

URL = "https://image.civitai.com/synthetic/sample.webm"
BODY = b"\x1a\x45\xdf\xa3" + b"fixture"


def test_generated_photo_preserves_canonical_identity_and_never_reinterprets_ambiguous_paths() -> (
    None
):
    root = "https://image.civitai.com/fixture/object_123"
    assert generated_photo_cover(root + "/original=true/photo-name.PNG") == (
        root + "/width=768/photo-name.PNG"
    )
    for source in (
        root + "/width=450/photo.png",
        root + "/original=true/video.webm",
        root + "/original=true/photo.png?token=opaque",
        root + "/original=true/%2e%2e%2Fimage.png",
        root + "/./original=true/photo.png",
        root.replace("image.civitai.com", "image.civitai.com.example.invalid")
        + "/original=true/photo.png",
    ):
        assert generated_photo_cover(source) is None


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


def test_gallery_cover_relay_keeps_a_separate_bounded_reservation() -> None:
    large = "https://image.civitai.com/synthetic/large.png"
    small = "https://image.civitai.com/synthetic/small.png"
    signature = bytes.fromhex("89504e470d0a1a0a")
    arrival, release = Event(), Event()

    def api(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers and "cookie" not in request.headers
        if str(request.url) == large:
            arrival.set()
            assert release.wait(timeout=4)
            content = signature + b"x" * MAX_COVER
        else:
            assert str(request.url) == small
            content = signature
        return httpx.Response(200, content=content, headers={"Content-Type": "image/png"})

    relay = MediaRelay(httpx.MockTransport(api))
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(relay.read, "daily-gallery", large, "image", None, True)
        try:
            assert arrival.wait(timeout=4)
            assert relay.read("daily-gallery", small, "image", None).body == signature
            with pytest.raises(MediaError) as busy:
                relay.read("other-gallery", small, "image", None, cover=True)
            assert busy.value.status == 429
        finally:
            release.set()
        with pytest.raises(MediaError) as oversized:
            pending.result(timeout=4)
        assert oversized.value.status == 413
    assert relay.read("daily-gallery", small, "image", None, cover=True).body == signature
    with pytest.raises(MediaError) as video:
        relay.read("daily-gallery", small, "video", None, cover=True)
    assert video.value.status == 416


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
    assert error.value.cover_retry_ms is None


def test_cover_wait_only_describes_the_existing_local_budget() -> None:
    attempts: list[httpx.Request] = []
    clock = [100.0]
    photo = "https://image.civitai.com/fixture/cover.png"

    def upstream(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        return httpx.Response(
            200, content=b"\x89PNG\r\n\x1a\ncover", headers={"Content-Type": "image/png"}
        )

    relay = MediaRelay(httpx.MockTransport(upstream), lambda: clock[0])
    for _ in range(12):
        assert relay.read("daily-gallery", photo, "image", None, True).status == 200
    clock[0] = 107.5
    with pytest.raises(MediaError) as error:
        relay.read("time-machine", photo, "image", None, True)
    assert error.value.status == 429 and error.value.cover_retry_ms == 2525
    assert len(attempts) == 12
    clock[0] = 110.025
    assert relay.read("time-machine", photo, "image", None, True).status == 200
    assert len(attempts) == 13
