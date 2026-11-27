"""Use the pinned legacy test harness against an exported source tree, never the active installation."""

import argparse
import importlib
import json
import os
import re
import socket
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

REVISION = "6a4f87afa32cd92d824c54a5af802fdf2d01350b"
TABS = {
    "tabGallery": "gallery",
    "tabTimeMachine": "time",
    "tabDiscovery": "profile",
}


def profile_fingerprint(source: Path, *, reacted_history: bool = False) -> dict[str, object]:
    """Ask the pinned summary/SQL code to render one of the shared profile corpora."""
    with tempfile.TemporaryDirectory(prefix="discovery-v3-profile-") as scratch:
        previous = os.environ.get("CIVITAI_HISTORY_DATA_DIR")
        os.environ["CIVITAI_HISTORY_DATA_DIR"] = scratch
        sys.path.insert(0, str(source))
        try:
            legacy = importlib.import_module("discovery.taste")
            store = legacy.TasteStore(Path(scratch) / "taste")
            stamp = "2026-08-15T00:00:00Z"
            with store.connect() as db:
                if reacted_history:
                    db.executemany(
                        "INSERT INTO reacted_images (image_id,creator_id,creator_username,"
                        "first_observed_at,last_observed_at) VALUES(?,336,'Legacy Alias',?,?)",
                        [(ident, stamp, stamp) for ident in range(1, 206)],
                    )
                    db.executemany(
                        "INSERT INTO reacted_reactions VALUES(?,'Heart')",
                        [(ident,) for ident in range(1, 206)],
                    )
                    db.executemany(
                        "INSERT INTO reacted_tags VALUES(?,?,?,'fixture')",
                        [
                            *((ident, 1, "common") for ident in range(1, 181)),
                            *((ident, 2, "rare") for ident in range(200, 205)),
                        ],
                    )
                    db.executemany(
                        "INSERT INTO tag_baseline VALUES(?,?,?)",
                        [(1, "common", 99), (2, "rare", 1)],
                    )
                    store._set_state(db, "baseline_images", 100)
                    store._set_state(db, "last_sync_at", stamp)
                    db.commit()
                    reacted: dict[str, object] = store.summary()
                    return reacted
                db.execute(
                    "INSERT INTO reacted_images "
                    "(image_id,creator_id,creator_username,first_observed_at,last_observed_at) "
                    "VALUES(200,336,'Legacy Alias',?,?)",
                    (stamp, stamp),
                )
                db.execute("INSERT INTO reacted_reactions VALUES(200,'Heart')")
                db.execute("INSERT INTO reacted_tags VALUES(200,2,'distinctive','fixture')")
                db.executemany(
                    "INSERT INTO tag_baseline VALUES(?,?,?)",
                    [(1, "generic", 90), (2, "distinctive", 5)],
                )
                for ident in range(1, 16):
                    db.execute(
                        "INSERT INTO recent_posts VALUES(?,?)",
                        (ident, f"2026-08-{ident:02d}T00:00:00Z"),
                    )
                    db.execute("INSERT INTO recent_post_tags VALUES(?,'generic')", (ident,))
                    if ident <= 5:
                        db.execute("INSERT INTO recent_post_tags VALUES(?,'distinctive')", (ident,))
                    db.execute(
                        "INSERT INTO recent_post_models VALUES(?,?)",
                        (ident, 99 if ident <= 8 else 100),
                    )
                for version in (99, 100):
                    db.execute(
                        "INSERT INTO recent_model_names VALUES(?,?,?,?,?)",
                        (version, version + 1000, f"Model {version}", f"Version {version}", stamp),
                    )
                for key, value in (
                    ("baseline_images", 100),
                    ("recent_work_complete", 1),
                    ("recent_work_at", stamp),
                    ("last_sync_at", stamp),
                ):
                    store._set_state(db, key, value)
            result: dict[str, object] = store.summary()
            return result
        finally:
            sys.path.remove(str(source))
            if previous is None:
                os.environ.pop("CIVITAI_HISTORY_DATA_DIR", None)
            else:
                os.environ["CIVITAI_HISTORY_DATA_DIR"] = previous


def capture(
    source: Path,
    output: Path,
    *,
    include_fingerprint: bool = False,
    include_reacted_history: bool = False,
) -> None:
    if source.resolve() != (Path.cwd() / "artifacts/p0/reference/source").resolve():
        raise ValueError("Run from repository root using the isolated reference export")
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(source / "tests"))
    os.environ["CAD_TEST_REPORT_DIR"] = str(output)
    os.environ["PYTHONUNBUFFERED"] = "1"
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    harness = importlib.import_module("community_harness")
    fixtures = importlib.import_module("v2_visual_baseline")
    profile = (
        profile_fingerprint(source, reacted_history=include_reacted_history)
        if include_fingerprint or include_reacted_history
        else None
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = harness.Harness(port=port, sample=False)
    for key in tuple(server.env):
        if key.upper().startswith(("CIVITAI_", "SUPABASE_")) and key != "CIVITAI_HISTORY_DATA_DIR":
            server.env.pop(key)
    results = []
    try:
        try:
            server.start()
        except RuntimeError:
            server.endpoint.verify()
            raise
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            for width, height in [(1440, 900), (768, 1024), (390, 844)]:
                page = browser.new_page(
                    viewport={"width": width, "height": height},
                    extra_http_headers=server.headers(),
                    service_workers="block",
                )
                errors, failures = [], []
                page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
                page.on(
                    "console",
                    lambda msg, errors=errors: (
                        errors.append(msg.text) if msg.type == "error" else None
                    ),
                )
                page.on(
                    "requestfailed",
                    lambda request, failures=failures: failures.append(request.failure),
                )
                page.on(
                    "response",
                    lambda response, failures=failures: (
                        failures.append(str(response.status)) if response.status >= 400 else None
                    ),
                )
                page.goto(server.base, wait_until="domcontentloaded")
                expect(page.locator("#welcomeConnect")).to_be_visible()
                page.screenshot(path=output / f"welcome-{width}.png")
                fixtures.install_fixture(page, server.base)
                if profile is not None:
                    page.route(
                        f"{server.base}/api/discovery/summary",
                        lambda route: route.fulfill(json=profile),
                    )
                page.reload(wait_until="domcontentloaded")
                expect(page.locator(".creator-card .image-button img[src]").first).to_be_visible()
                for tab, scene in TABS.items():
                    page.locator(f"#{tab}").click()
                    expect(page.locator(f"#{tab}")).to_have_attribute("aria-pressed", "true")
                    if scene == "gallery":
                        page.locator("#filterToggle").click()
                        expect(page.locator("#filterPanel")).to_be_visible()
                        page.screenshot(path=output / f"filters-{width}.png")
                        page.keyboard.press("Escape")
                        expect(page.locator("#filterPanel")).to_be_hidden()
                    page.screenshot(path=output / f"{scene}-{width}.png")
                    if scene == "profile" and include_fingerprint:
                        fingerprint = page.locator("#creativeFingerprint")
                        expect(fingerprint).to_contain_text("Built from 15 images")
                        expect(fingerprint).to_contain_text("Model 99")
                        fingerprint.screenshot(path=output / f"fingerprint-{width}.png")
                    if scene == "profile" and include_reacted_history:
                        expect(page.locator("#summaryRow")).to_contain_text("205")
                        tags = page.locator("#topTags")
                        expect(tags).to_contain_text("5 · 2.4%")
                        expect(page.locator("#distinctiveTags")).to_contain_text("×2.4")
                        tags.locator("..").screenshot(path=output / f"reacted-tags-{width}.png")
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= innerWidth + 1"
                    ), (scene, width)
                page.reload(wait_until="domcontentloaded")
                expect(page.locator("#tabDiscovery")).to_have_attribute("aria-pressed", "true")
                assert not errors and not failures, (width, errors, failures)
                results.append(
                    {"width": width, "height": height, "errors": errors, "failures": failures}
                )
                page.close()
    finally:
        server.stop()
    (output / "browser.json").write_text(
        json.dumps({"revision": REVISION, "scenarios": results}, indent=2), encoding="utf-8"
    )


def inventory(source: Path, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    server = (source / "server.py").read_text(encoding="utf-8")
    routes = sorted(set(re.findall(r"""['"](/api/[^'"\s]+)['"]""", server)))
    discovery = source / "discovery"
    tables = {}
    for file in sorted(discovery.glob("*.py")):
        names = re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", file.read_text(encoding="utf-8"))
        if names:
            tables[file.name] = sorted(set(names))
    data = {
        "revision": REVISION,
        "routes_in_source": routes,
        "sql_create_tables_in_services": tables,
        "files": {
            area: sorted(
                p.relative_to(source).as_posix()
                for p in (source / area).rglob("*")
                if p.is_file() and "__pycache__" not in p.parts
            )
            for area in ("discovery", "tests", "static", "supabase", "scripts", ".github")
        },
    }
    (output / "inventory.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    print({key: len(value) for key, value in data["files"].items()})
    print(f"Route literals: {len(routes)}. SQL tables: {sum(map(len, tables.values()))}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    profile_modes = parser.add_mutually_exclusive_group()
    profile_modes.add_argument("--profile-fingerprint", action="store_true")
    profile_modes.add_argument("--profile-reacted-tags", action="store_true")
    args = parser.parse_args()
    inventory(args.source.resolve(), args.output.resolve())
    capture(
        args.source.resolve(),
        args.output.resolve(),
        include_fingerprint=args.profile_fingerprint,
        include_reacted_history=args.profile_reacted_tags,
    )
