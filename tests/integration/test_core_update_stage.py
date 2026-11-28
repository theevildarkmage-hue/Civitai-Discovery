import hashlib
import json
import stat
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from discovery_core.core_release import CoreAsset, CoreRelease, CoreReleaseError
from discovery_core.core_update_stage import runtime_image, stage_release


def package(
    *,
    add: tuple[tuple[str | zipfile.ZipInfo, bytes], ...] = (),
    version: str = "4.1.0",
    entrypoint: bool = True,
) -> bytes:
    binary = BytesIO()
    with zipfile.ZipFile(binary, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr(
            "release-identity.json",
            json.dumps(
                {
                    "schema": 1,
                    "product": "civitai-discovery",
                    "version": version,
                    "channel": "stable",
                    "tag": "v4.1.0",
                    "source_commit": "b" * 40,
                    "platform": "windows-x64",
                    "source_dirty": False,
                }
            ),
        )
        if entrypoint:
            zipped.writestr("runtime/discovery.exe", b"test executable marker")
        zipped.writestr("runtime/assets/page.html", b"<h1>Disposable fixture</h1>")
        for name, payload in add:
            zipped.writestr(name, payload)
    return binary.getvalue()


def release_for(body: bytes) -> tuple[CoreRelease, CoreAsset]:
    asset = CoreAsset(
        platform="windows-x64",
        name="civitai-discovery-4.1.0-windows-x64.zip",
        sha256=hashlib.sha256(body).hexdigest(),
        size=len(body),
    )
    release = CoreRelease(
        product="civitai-discovery",
        version="4.1.0",
        tag="v4.1.0",
        channel="stable",
        source_commit="b" * 40,
        assets=(asset,),
    )
    return release, asset


def test_signed_package_stages_only_after_exact_stream_integrity(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    saved = data / "archive.sqlite"
    saved.write_bytes(b"independent archive canary")
    install = tmp_path / "install"
    install.mkdir()
    executable = install / "discovery.exe"
    executable.write_bytes(b"running executable canary")
    body = package()
    release, asset = release_for(body)
    path = tmp_path / "staging"
    staged = stage_release(
        path, release, asset, (body[i : i + 37] for i in range(0, len(body), 37))
    )
    assert staged == path / asset.sha256 and staged.is_dir()
    assert (staged / "release.zip").read_bytes() == body
    assert (staged / "tree/runtime/discovery.exe").read_bytes() == b"test executable marker"
    assert saved.read_bytes() == b"independent archive canary"
    assert executable.read_bytes() == b"running executable canary"
    with pytest.raises(CoreReleaseError, match="package-staging"):
        stage_release(path, release, asset, (body,))
    assert list(path.iterdir()) == [staged]


def test_boot_revalidates_exact_signed_bytes_without_trusting_the_staged_tree(
    tmp_path: Path,
) -> None:
    body = package()
    release, asset = release_for(body)
    install = tmp_path / "install"
    ready = stage_release(install / "versions", release, asset, (body,))
    (ready / "tree/runtime/discovery.exe").write_bytes(b"out-of-band edit")
    with runtime_image(install, release, asset) as (executable, _lease):
        assert executable.read_bytes() == b"test executable marker"
        disposable = executable.parents[2]
        assert disposable.is_dir() and executable.is_relative_to(install / "runtime-scratch")
    assert not disposable.exists()
    (ready / "release.zip").write_bytes(b"z" + body[1:])
    with (
        pytest.raises(CoreReleaseError, match="package-digest"),
        runtime_image(install, release, asset),
    ):
        raise AssertionError("altered staged bytes must not become executable")
    assert not any((install / "runtime-scratch").iterdir())


@pytest.mark.parametrize(
    "failure",
    [
        "digest",
        "short",
        "long",
        "identity",
        "entrypoint",
        "directory",
        "escape",
        "device",
        "link",
        "case-alias",
        "file-parent",
        "data-directory",
    ],
)
def test_rejected_core_package_leaves_no_staging_or_active_change(
    tmp_path: Path, failure: str
) -> None:
    link = zipfile.ZipInfo("runtime/link")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    additions: dict[str, tuple[tuple[str | zipfile.ZipInfo, bytes], ...]] = {
        "escape": (("runtime/../escape.exe", b"invalid"),),
        "device": (("runtime/con.dll", b"invalid"),),
        "link": ((link, b"../../outside"),),
        "case-alias": (("runtime/Assets/file", b"invalid"),),
        "file-parent": (("runtime/assets", b"invalid"),),
        "data-directory": (("data/settings.json", b"invalid"),),
    }
    original = package(
        add=additions.get(failure, ()),
        version="4.2.0" if failure == "identity" else "4.1.0",
        entrypoint=failure != "entrypoint",
    )
    if failure == "directory":
        original = original[:-1] + b"\x01"
    release, asset = release_for(original)
    transfer = {
        "digest": b"x" + original[1:],
        "short": original[:-1],
        "long": original + b"\x00",
    }.get(failure, original)
    original_install = tmp_path / "discovery.exe"
    original_install.write_bytes(b"old version")
    staging = tmp_path / "staging"
    with pytest.raises(CoreReleaseError, match="package-"):
        stage_release(staging, release, asset, (transfer,))
    assert staging.is_dir() and not any(staging.iterdir())
    assert original_install.read_bytes() == b"old version"
    assert not (tmp_path / "escape.exe").exists()
