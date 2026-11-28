import base64
import re
import struct
import zlib
from collections import Counter
from pathlib import Path

import pytest

from scripts import guard
from scripts.guard import (
    LOCAL_LIST_NAME,
    ROOT,
    examine,
    history_findings,
    pixel_only_png,
    private_identity_in,
    read_denylist,
    valid_staged_identity,
)
from scripts.parity_progress import summary


def test_synthetic_secret() -> None:
    fake = "gh" + "p_" + "x" * 36
    assert examine("example.txt", fake, []) == ["credential token"]


def test_literal_credential_findings_use_categories_without_echoing_data() -> None:
    synthetic = "fixture-secret-" + "q" * 26
    for key in ("access_token", "client_secret", "password", "service_role_key"):
        value = f'"{key}": "{synthetic}"'
        assert examine("sample.txt", value, []) == ["literal credential assignment"]
    encoded = ".".join("eyJ" + "A" * 26 if i < 2 else "B" * 32 for i in range(3))
    assert examine("sample.txt", encoded, []) == ["JWT-shaped credential"]
    assert examine("sample.txt", "client_secret = settings.client_secret", []) == []
    unquoted = "token = " + "Fixture" + "34A" * 9
    assert examine("sample.txt", unquoted, []) == ["unquoted credential assignment"]
    literal = '"secret": "' + "FixtUre" + "39k" * 4 + '"'
    assert examine("sample.txt", literal, []) == ["short or generic credential assignment"]


def test_web_flow_exception_is_only_for_commit_metadata() -> None:
    oid = b"a" * 40
    webflow = guard.WEB_COMMITTER.encode("ascii")

    def frame(data: bytes) -> bytes:
        return oid + b" commit " + str(len(data)).encode() + b"\n" + data + b"\n"

    author = b"author Fixture <fixture@users.noreply.github.com> 0 +0000\n"
    commit = b"committer " + webflow + b" 0 +0000\n"
    assert not history_findings(
        frame(author + commit + b"gpgsig synthetic\n\nmessage"), {oid}, [], 20
    )
    assert history_findings(frame(author + commit + b"\nmessage"), {oid}, [], 20)
    assert history_findings(
        frame(author + commit + b"gpgsig synthetic\n\n" + webflow), {oid}, [], 20
    )


def test_reviewed_header_rejects_ancillary_chunks_bad_crc_and_trailers() -> None:
    header = (ROOT / "apps/web-shell/src/discovery-header.png").read_bytes()
    assert pixel_only_png(header)
    kind_and_data = b"caBXsynthetic"
    extra = struct.pack(">I", len(kind_and_data) - 4) + kind_and_data
    extra += struct.pack(">I", zlib.crc32(kind_and_data))
    assert not pixel_only_png(header[:33] + extra + header[33:])
    assert not pixel_only_png(header[:-1] + bytes([header[-1] ^ 1]))
    assert not pixel_only_png(header + b"synthetic")


def test_module_import_boundary() -> None:
    assert examine("modules/demo/index.ts", 'import { app } from "@discovery/core";', []) == [
        "forbidden dependency direction"
    ]
    assert examine("modules/demo/index.ts", 'import { sdk } from "@discovery/sdk";', []) == []
    assert examine("modules/demo/index.ts", 'import "../other/index";', []) == [
        "forbidden dependency direction"
    ]
    assert examine("apps/core-server/src/discovery_core/main.py", "import json", []) == []


def test_private_denylist_and_path() -> None:
    assert examine("status.txt", "only SyntheticIdentifier", ["syntheticidentifier"]) == [
        "private denylist match"
    ]


@pytest.mark.parametrize(
    "variation",
    [
        "Synthetic\u200b Identifier",
        "Synthetic/identifier",
        "Synthet\u0456c Identifier",
        "Synthetic%20Identifier",
        base64.b64encode(b"Synthetic Identifier").decode("ascii"),
        base64.b32encode(b"Synthetic Identifier").decode("ascii"),
        base64.b85encode(b"Synthetic Identifier").decode("ascii"),
        base64.b64encode(base64.b64encode(b"Synthetic Identifier")).decode("ascii"),
        b"Synthetic Identifier".hex(),
        "Synthetic&#32;Identifier",
        "U3ludGhldGljIElk\nZW50aWZpZXI=",
    ],
)
def test_private_variant_scan_is_sanitized(variation: str) -> None:
    assert private_identity_in(variation, ["Synthetic Identifier"])
    assert examine("status.txt", variation, ["Synthetic Identifier"]) == ["private denylist match"]


def test_public_email_domain_is_exact_not_a_prefix() -> None:
    host = "users.noreply.github.com"
    assert not examine("public.txt", f"sample@{host}", [])
    assert "non-pseudonymous email" in examine("public.txt", f"sample@{host}.invalid", [])


def test_history_scan_covers_ref_and_complete_path_without_printing_them(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    outputs = {
        ("rev-list", "--objects", "--all", "--reflog", "HEAD"): b"",
        ("rev-parse", "--show-object-format"): b"sha1\n",
        ("cat-file", "--batch-all-objects", "--batch"): b"",
        ("for-each-ref", "--format=%(refname)"): b"refs/heads/Synthetic-Identifier\n",
        ("log", "--all", "--reflog", "HEAD", "--format=", "--name-only", "-z"): (
            b"Synthetic/Identifier/readme.md\x00"
        ),
    }
    monkeypatch.setattr(guard, "git", lambda *args: outputs[args])
    assert guard.verify_history(["Synthetic Identifier"])
    result = capsys.readouterr().err
    assert "match in local Git refs" in result and "match in local historical paths" in result
    assert "Synthetic" not in result and "Identifier" not in result


def test_guard_parser_failure_never_prints_the_source_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def malformed() -> int:
        raise SyntaxError("synthetic private detail")

    monkeypatch.setattr(guard, "inspect_repository", malformed)
    assert guard.main() == 1
    assert capsys.readouterr().err == "Guard: repository verification could not be completed\n"


def test_private_list_discovery_accepts_bom_and_cannot_be_bypassed_by_override(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "metadata"
    (directory / "info").mkdir(parents=True)
    primary = directory / "info" / LOCAL_LIST_NAME
    supplement = directory / "info" / "synthetic.txt"
    primary.write_text("Synthetic Person\n", encoding="utf-8-sig")
    supplement.write_text("Synthetic Handle", encoding="utf-8")
    assert read_denylist(directory, required=True, extra=supplement) == [
        "synthetic handle",
        "synthetic person",
    ]
    assert examine("example.txt", "Ｓｙｎｔｈｅｔｉｃ Person", read_denylist(directory)) == [
        "private denylist match"
    ]
    with pytest.raises(ValueError):
        read_denylist(directory, extra=tmp_path / "reachable.txt")
    primary.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        read_denylist(directory, required=True, extra=supplement)


def test_history_checks_deleted_content_commit_messages_and_filenames() -> None:
    def frame(key: bytes, kind: bytes, data: bytes) -> bytes:
        return b" ".join((key, kind, str(len(data)).encode())) + b"\n" + data + b"\n"

    known, deleted, commit, tree = (key * 40 for key in (b"a", b"b", b"c", b"d"))
    sample = (
        frame(known, b"blob", b"public source")
        + frame(deleted, b"blob", b"former Synthetic Alias")
        + frame(
            commit,
            b"commit",
            b"author Alias <synthetic@users.noreply.github.com> 0 +0000\n\nSynthetic Alias",
        )
        + frame(tree, b"tree", b"100644 Synthetic Alias.txt\0" + bytes(20))
    )
    assert history_findings(sample, {known, commit, tree}, ["synthetic alias"], 20) == {
        "private denylist match in local Git history": 3,
    }


@pytest.mark.parametrize(
    "name",
    [
        "archive.sqlite-wal",
        "retained-archive-fixture/archive.sqlite-shm.detached",
        "archive-recovery-stage-fixture/stage.txt",
        "runtime-scratch/boot-fixture/private-state.txt",
        "session.db-shm",
        "capture.har",
        "output.log",
        "identity.vault",
        "signing.key",
        "credentials.pem",
        "upload.cadapp",
        "content-controls.json",
        "content-tags.json",
        "content-verified-ratings.json",
        "boot-state.json",
        "server.lock",
        "snapshot.owner-proof",
        "module-revocations.json.retained-fixture",
        "package-provenance/receipt.json",
        "retained-content-tags-fixture/notes.txt",
    ],
)
def test_privacy_guard_rejects_local_artifacts_even_as_text(name: str) -> None:
    assert examine(f"unused/{name}", "plain text", []) == ["local runtime or evidence artifact"]


def test_privacy_guard_rejects_serialized_absolute_path() -> None:
    encoded_path = "C:" + "\\" * 2 + "Users" + "\\" * 2 + "SyntheticOwner"
    assert examine("status.txt", encoded_path, []) == ["private absolute path"]


def test_privacy_guard_requires_the_configured_repository_pseudonym() -> None:
    email = "synthetic@users.noreply.github.com"
    identity = f"Synthetic Alias <{email}>"
    assert valid_staged_identity("Synthetic Alias", email, identity, [])
    assert not valid_staged_identity("", email, identity, [])
    assert not valid_staged_identity("Another Alias", email, identity, [])
    assert not valid_staged_identity("Synthetic Alias", email, identity, ["synthetic alias"])


def test_sdk_cannot_call_transport_or_import_shell_or_core() -> None:
    sdk = "packages/sdk/src/artwork-card.ts"
    assert examine(sdk, 'fetch("/api/raw");', []) == ["unbrokered SDK or module transport"]
    for dependency in ("@discovery/web-shell", "@discovery/core", "../../../modules/time-machine"):
        assert examine(sdk, f'import "{dependency}";', []) == ["forbidden dependency direction"]
    assert examine("modules/daily-gallery/view.ts", 'card.className = "artist-card";', []) == [
        "artwork card DOM outside shared SDK"
    ]


def test_all_artwork_blocks_render_the_same_sdk_component() -> None:
    shell = ROOT / "apps/web-shell/src"
    for adapter in ("gallery.ts", "history-cards.ts", "community.ts", "apps.ts"):
        source = (shell / adapter).read_text(encoding="utf-8")
        assert "packages/sdk/src/artwork-card" in source
        assert "renderArtworkCard(" in source
        assert examine(f"apps/web-shell/src/{adapter}", source, []) == []
    history = (shell / "history.ts").read_text(encoding="utf-8")
    assert re.search(r'from ["\']\./history-cards["\']', history)
    assert "mountHistoryCards(" in history
    assert examine("apps/web-shell/src/history.ts", history, []) == []


def test_primary_follow_control_is_shared_by_artwork_and_profile() -> None:
    for adapter in ("packages/sdk/src/artwork-card.ts", "apps/web-shell/src/profile.ts"):
        source = (ROOT / adapter).read_text(encoding="utf-8")
        assert "creatorFollowControl(" in source
        assert "Check follow status for" not in source
    shared = (ROOT / "packages/sdk/src/creator-follow.ts").read_text(encoding="utf-8")
    assert examine("packages/sdk/src/creator-follow.ts", shared, []) == []


def test_profile_and_settings_share_account_content_refresh() -> None:
    prefix = "apps/web-shell/src"
    main = (ROOT / prefix / "main.ts").read_text(encoding="utf-8")
    assert main.count('"/api/content-controls"') == 1
    assert "accountContentSummary(" in main
    assert "contentSummary.bind(" in main and "contentSummary.addProfilePanel" in main
    for filename in ("profile.ts", "apps.ts"):
        adapter = (ROOT / prefix / filename).read_text(encoding="utf-8")
        assert "addContentSummary" in adapter and '"/api/content-controls"' not in adapter
    sdk = "packages/sdk/src/account-content-summary.ts"
    assert examine(sdk, (ROOT / sdk).read_text(encoding="utf-8"), []) == []


def test_settings_and_profile_use_one_capture_field_definition() -> None:
    main = (ROOT / "apps/web-shell/src/main.ts").read_text(encoding="utf-8")
    profile = (ROOT / "apps/web-shell/src/profile.ts").read_text(encoding="utf-8")
    sdk = "packages/sdk/src/capture-schedule.ts"
    shared = (ROOT / sdk).read_text(encoding="utf-8")
    assert "captureFields()" in main and "addCapturePanel(section" in main
    assert "platform?.addCaptureControls(section)" in profile
    assert 'captureFields("profile-collection")' in shared
    assert '"/api/capture"' not in profile and examine(sdk, shared, []) == []


def test_runtime_video_is_created_by_shared_sdk_only() -> None:
    player = 'document.createElement("video");'
    assert examine("packages/sdk/src/video-playback.ts", player, []) == []
    assert examine("apps/web-shell/src/example.ts", player, []) == [
        "video player outside shared SDK"
    ]
    assert examine("modules/example/view.tsx", "<video controls/>", []) == [
        "video player outside shared SDK"
    ]
    assert examine("apps/web-shell/additional.html", "<video></video>", []) == [
        "video player outside shared SDK"
    ]


def test_archive_calendar_is_brokered_by_core_and_drawn_by_sdk() -> None:
    shell = (ROOT / "apps/web-shell/src/gallery.ts").read_text(encoding="utf-8")
    path = "packages/sdk/src/archive-calendar.ts"
    shared = (ROOT / path).read_text(encoding="utf-8")
    assert "archiveCalendar(" in shell and shell.count("/api/app-gallery-calendar") == 1
    assert "api/" not in shared and examine(path, shared, []) == []
    assert "archive-calendar-grid" not in shell


def test_gallery_build_controls_use_shared_confirmation_and_no_transport_authority() -> None:
    path = "packages/sdk/src/gallery-build.ts"
    shared = (ROOT / path).read_text(encoding="utf-8")
    host = (ROOT / "apps/web-shell/src/gallery.ts").read_text(encoding="utf-8")
    broker = (ROOT / "apps/web-shell/src/apps.ts").read_text(encoding="utf-8")
    assert "confirmAction(" in shared and "galleryBuildPanel(" in host
    assert "/api/app-gallery-build" not in shared and "/api/app-gallery-build" not in host
    assert broker.count("/api/app-gallery-build") == 1 and examine(path, shared, []) == []


def test_duplicate_signal_is_a_brokered_sdk_report() -> None:
    path = "packages/sdk/src/archive-duplicates.ts"
    report = (ROOT / path).read_text(encoding="utf-8")
    shell = (ROOT / "apps/web-shell/src/data.ts").read_text(encoding="utf-8")
    assert "archiveDuplicates(" in shell and shell.count("/api/data/duplicates") == 1
    assert "/api/" not in report and examine(path, report, []) == []


def test_legacy_archive_import_is_a_trusted_storage_operation() -> None:
    path = "packages/sdk/src/legacy-archive.ts"
    shared = (ROOT / path).read_text(encoding="utf-8")
    shell = (ROOT / "apps/web-shell/src/data.ts").read_text(encoding="utf-8")
    assert "legacyArchivePanel(" in shell and shell.count("/api/legacy-archive") == 2
    assert "confirmAction(" in shared and "/api/" not in shared and examine(path, shared, []) == []
    for manifest in (ROOT / "modules").glob("*/app.json"):
        assert "legacy-archive" not in manifest.read_text(encoding="utf-8")


def test_archive_integrity_controls_are_brokered_only_by_the_trusted_shell() -> None:
    path = "packages/sdk/src/archive-integrity.ts"
    shared = (ROOT / path).read_text(encoding="utf-8")
    shell = (ROOT / "apps/web-shell/src/data.ts").read_text(encoding="utf-8")
    assert "confirmAction(" in shared and "/api/" not in shared and examine(path, shared, []) == []
    assert "archiveIntegrity(" in shell and shell.count("/api/data/integrity") == 2


def test_reading_position_is_shared_without_authorizing_a_read() -> None:
    path = "packages/sdk/src/viewport-position.ts"
    shared = (ROOT / path).read_text(encoding="utf-8")
    assert "/api/" not in shared and "sessionStorage" not in shared
    assert examine(path, shared, []) == []


def test_model_picker_does_not_own_gallery_preference_authority() -> None:
    path = "packages/sdk/src/model-picker.ts"
    shared = (ROOT / path).read_text(encoding="utf-8")
    gallery = (ROOT / "apps/web-shell/src/gallery.ts").read_text(encoding="utf-8")
    core = (ROOT / "apps/core-server/src/discovery_core/main.py").read_text(encoding="utf-8")
    assert "modelPicker(" in shared and "modelPicker(" in gallery
    assert "/api/" not in shared and "localStorage" not in shared
    assert examine(path, shared, []) == []
    assert "registry.gallery_media_preference" in core
    for name in ("gallery.ts", "history.ts"):
        host = (ROOT / "apps/web-shell/src" / name).read_text(encoding="utf-8")
        assert "captureViewport()" in host and "restoreViewport(" in host
        assert "layoutKey(" in host and "section.isConnected" in host
    storage = (ROOT / "apps/web-shell/src/reading-session.ts").read_text(encoding="utf-8")
    assert "sessionStorage" in storage and "localStorage" not in storage


def test_every_requirement_has_exactly_one_primary_layer() -> None:
    boundaries = (ROOT / "docs/CORE_MODULE_BOUNDARIES.md").read_text(encoding="utf-8")
    approved, parity = boundaries.split("### v3 behavioral requirement ownership", 1)
    for table, file, ids in (
        (
            approved.split("## Approved requirement ownership", 1)[1],
            "Civitai_Discovery_4_Implementation_Playbook.md",
            r"R\d{2}",
        ),
        (
            parity.split("## Enforcement and acceptance", 1)[0],
            "docs/V3_FEATURE_PARITY.md",
            r"[A-Z]\d{2}",
        ),
    ):
        requirements = (ROOT / file).read_text(encoding="utf-8")
        expected = Counter(re.findall(rf"^\| ({ids}) \|", requirements, re.MULTILINE))
        mapped = Counter(
            ident
            for line in table.splitlines()
            if line.startswith("| ")
            for ident in re.findall(rf"\b{ids}\b", line.split("|")[2])
        )
        assert expected and mapped == expected


def test_foundation_progress_counts_whole_requirements_once() -> None:
    partial = "| D01 | Partial behavior. <!-- disposition: partial --> | two passing tests |"
    passed = "| D02 | Clause verified. <!-- disposition: passed --> | a passing test |"
    table = summary(partial + "\n" + passed)
    assert "| Passed | 1 |" in table
    assert "| Partial | 1 |" in table
    assert "| **Total** | **2** |" in table
    with pytest.raises(ValueError, match="D01"):
        summary(partial + "\n" + partial)
    with pytest.raises(ValueError, match="D01"):
        summary(partial.replace("partial -->", "unknown -->"))
    fixture = passed.replace("passed -->", "fixture-only -->")
    assert "| Fixture-only | 1 |" in summary(fixture)
    difference = passed.replace("passed -->", "intentional difference -->")
    assert "| Intentional difference | 1 |" in summary(difference)
    for marker in ("acceptance-open:", "acceptance-open", "Acceptance-Open:"):
        with pytest.raises(ValueError, match="D02"):
            summary(passed + f" <!-- {marker} live verification -->")
