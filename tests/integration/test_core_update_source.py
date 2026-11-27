from pathlib import Path

import httpx
import pytest
from discovery_core.core_release import MAX_RECEIPT, CoreAsset, CoreReleaseError
from discovery_core.core_update_source import MANIFEST, HttpsReleaseSource, LocalReleaseSource

ASSET = CoreAsset(
    platform="windows-x64",
    name="civitai-discovery-4.1.0-windows-x64.zip",
    sha256="a" * 64,
    size=4,
)


def test_https_source_only_reads_the_fixed_paths_without_credentials() -> None:
    calls: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.host == "releases.test"
        assert request.headers.get("accept-encoding") == "identity"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        assert request.url.params == httpx.QueryParams({})
        calls.append(request.url.path)
        return httpx.Response(200, content=b"test")

    source = HttpsReleaseSource("https://releases.test/core/v4", httpx.MockTransport(transport))
    assert source.manifest() == b"test"
    with source.asset(ASSET) as payload:
        assert b"".join(payload) == b"test"
    assert calls == [f"/core/v4/{MANIFEST}", f"/core/v4/{ASSET.name}"]


@pytest.mark.parametrize("failure", ["redirect", "encoding", "length", "body", "timeout"])
def test_https_source_refuses_unverified_transport_responses(failure: str) -> None:
    calls = []

    def transport(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if failure == "redirect":
            return httpx.Response(307, headers={"location": "https://other.test/archive"})
        if failure == "encoding":
            return httpx.Response(200, headers={"content-encoding": "gzip"})
        if failure == "length":
            return httpx.Response(200, headers={"content-length": str(MAX_RECEIPT + 1)})
        if failure == "body":
            return httpx.Response(
                200, content=b"c" * (MAX_RECEIPT + 1), headers={"content-length": "1"}
            )
        raise httpx.ReadTimeout("fixture timeout", request=request)

    source = HttpsReleaseSource("https://releases.test/core", httpx.MockTransport(transport))
    with pytest.raises(CoreReleaseError, match="release-(source|size)"):
        source.manifest()
    assert calls == ["releases.test"]


@pytest.mark.parametrize(
    "url",
    [
        "http://releases.test",
        "https://u:p@example.org",
        "https://releases.test/core?channel=stable",
        "https://releases.test/../tmp",
        "https://releases.test:0",
    ],
)
def test_https_source_rejects_noncanonical_launcher_addresses(url: str) -> None:
    with pytest.raises(CoreReleaseError, match="release-source"):
        HttpsReleaseSource(url)


def test_local_source_is_read_only_and_bounded(tmp_path: Path) -> None:
    source = LocalReleaseSource(tmp_path)
    manifest = tmp_path / MANIFEST
    manifest.write_bytes(b"receipt")
    file = tmp_path / ASSET.name
    file.write_bytes(b"test")
    assert source.manifest() == b"receipt"
    with source.asset(ASSET) as payload:
        assert b"".join(payload) == b"test"
    assert manifest.read_bytes() == b"receipt" and file.read_bytes() == b"test"
    file.write_bytes(b"too long")
    with pytest.raises(CoreReleaseError, match="release-source"), source.asset(ASSET):
        pass
    invalid = ASSET.model_copy(update={"name": "..\\escape.zip"})
    with pytest.raises(CoreReleaseError, match="asset-identity"), source.asset(invalid):
        pass
