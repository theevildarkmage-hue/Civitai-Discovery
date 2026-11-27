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
from urllib.parse import urlsplit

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
    include_calendar: bool = False,
    include_hashes: bool = False,
    include_migrated_gallery: bool = False,
    include_gallery_paging: bool = False,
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
    calendar: list[dict[str, object]] | None = None
    if include_calendar:
        # The two written halves and the partial evening mirror the v4 browser replay.
        with tempfile.TemporaryDirectory(prefix="discovery-v3-calendar-") as scratch:
            previous = os.environ.get("CIVITAI_HISTORY_DATA_DIR")
            os.environ["CIVITAI_HISTORY_DATA_DIR"] = scratch
            sys.path.insert(0, str(source))
            try:
                history = importlib.import_module("discovery.history")
                archive = history.HistoryArchive(Path(scratch) / "history", "Soft")
                with archive.connect() as db:
                    db.executemany(
                        "INSERT INTO days(day,complete) VALUES(?,?)",
                        [
                            (f"{day}#{period}", int(day != "2024-10-28" or period == "evening"))
                            for day in ("2024-10-12", "2024-10-28", "2024-11-03")
                            for period in ("morning", "evening")
                        ],
                    )
                calendar = archive.calendar_days()
            finally:
                sys.path.remove(str(source))
                if previous is None:
                    os.environ.pop("CIVITAI_HISTORY_DATA_DIR", None)
                else:
                    os.environ["CIVITAI_HISTORY_DATA_DIR"] = previous
        (output / "calendar-coverage.json").write_text(
            json.dumps(calendar, indent=2), encoding="utf-8"
        )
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
        if include_migrated_gallery or include_gallery_paging:
            sys.path.insert(0, str(source))
            try:
                history = importlib.import_module("discovery.history")
                migrated = history.HistoryArchive(server.root / "history", "Soft")
                entries = (
                    [
                        {
                            "id": ident,
                            "createdAt": f"2024-11-03T06:{ident % 60:02d}:00Z",
                            "username": f"Artist {ident:02d}" if ident <= 40 else "High volume",
                            "url": "https://image.civitai.com/fixture/a.png",
                            "width": 100,
                            "height": 200,
                            "type": "image",
                            "browsingLevel": 1,
                            "stats": {"reactionCount": max(0, 100 - ident)},
                        }
                        for ident in (*range(1, 41), *range(100, 150))
                    ]
                    if include_gallery_paging
                    else [
                        {
                            "id": 1,
                            "createdAt": "2024-11-03T12:00:00Z",
                            "username": "FixtureArtist",
                            "url": "https://image.civitai.com/fixture/a.png",
                            "visualHash": "fixture-hash",
                            "width": 100,
                            "height": 200,
                            "type": "image",
                            "browsingLevel": 1,
                            "baseModel": "Pony",
                            "stats": {"reactionCount": 18, "likeCount": 2},
                        }
                    ]
                )
                migrated._upsert_normalized(entries, forced_date="2024-11-03")
                with migrated.connect() as db:
                    db.execute("""INSERT INTO days(day,complete,start_utc,end_utc,content_rating)
                        VALUES('2024-11-03',1,'2024-11-03T05:00:00Z','2024-11-04T06:00:00Z','Soft')""")
                migrated.build_artist_index("2024-11-03")
            finally:
                sys.path.remove(str(source))
        if include_hashes:
            sys.path.insert(0, str(source))
            try:
                history = importlib.import_module("discovery.history")
                report_archive = history.HistoryArchive(server.root / "history", "Soft")
                entries = (
                    (1, "2026-08-23", "CreatorA", "UcPPx|WB_N%Mn-oftRWB%Mxbt7WVxuRjWBt7"),
                    (2, "2026-08-23", "CreatorB", "UcPPx|WB_N%Mn-oftRWB%Mxbt7WVxuRjWBt7"),
                    (3, "2026-08-23", "CreatorC", "different-hash"),
                    (4, "2026-08-23", "NoHash", None),
                    (5, "2026-08-24", "CreatorA", "UcPPx|WB_N%Mn-oftRWB%Mxbt7WVxuRjWBt7"),
                )
                for ident, day, name, fingerprint in entries:
                    report_archive._upsert_normalized(
                        [
                            {
                                "id": ident,
                                "createdAt": f"{day}T12:00:00Z",
                                "username": name,
                                "url": f"https://image.civitai.com/fixture/{ident}.png",
                                "visualHash": fingerprint,
                                "width": 1024,
                                "height": 1209,
                                "type": "image",
                                "browsingLevel": 2,
                            }
                        ],
                        forced_date=day,
                    )
                with report_archive.connect() as db:
                    db.executemany(
                        "INSERT OR IGNORE INTO block_images VALUES(?,?)",
                        [(day + "#morning", ident) for ident, day, _, _ in entries],
                    )
            finally:
                sys.path.remove(str(source))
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
                if include_migrated_gallery or include_gallery_paging:
                    fixtures.install_fixture(page, server.base)

                    # Use the pinned backend for the same saved artwork. Keep account and
                    # provider/CDN responses synthetic, and never run collection on v3.
                    def saved_replay(route):
                        url = urlsplit(route.request.url)
                        path = url.path
                        if f"{url.scheme}://{url.netloc}" == server.base and path in {
                            "/api/history/config",
                            "/api/history/status",
                            "/api/history/blocks",
                            "/api/history/day",
                            "/api/history/artists",
                            "/api/history/calendar",
                            "/api/history/models",
                            "/api/update/status",
                        }:
                            route.continue_()
                        elif url.hostname == "image.civitai.com" and path == "/fixture/a.png":
                            route.fulfill(
                                content_type="image/png", path=output / "fixture-cover.png"
                            )
                        else:
                            route.fallback()

                    page.route("**/*", saved_replay)
                    page.add_init_script("""if (!sessionStorage.getItem('civitai-feed-state')) {
                        sessionStorage.setItem('civitai-feed-state', JSON.stringify({
                            date:'2024-11-03', segment:'all', view:'discovery', models:[],
                            media:'all', loaded:1, scrollY:0}));
                    }""")
                    page.goto(server.base, wait_until="domcontentloaded")
                    if include_gallery_paging:
                        artists = page.locator(".creator-card .creator-identity strong")
                        expect(artists).to_have_count(24)
                        expect(page.locator("#summary")).to_contain_text(
                            "40 artists · 40 images · showing 24"
                        )
                        expect(page.locator("#summary")).to_contain_text(
                            "1 hidden by Gallery preferences"
                        )
                        page.screenshot(path=output / f"paging-first-{width}.png")
                        page.evaluate(
                            "window.firstArtist = document.querySelector('.creator-card')"
                        )
                        page.locator("#loadSentinel").scroll_into_view_if_needed()
                        page.mouse.move(width / 2, height - 60)
                        page.mouse.wheel(0, 130)
                        expect(artists).to_have_text(
                            [f"Artist {ident:02d}" for ident in range(1, 41)]
                        )
                        assert page.evaluate(
                            "window.firstArtist === document.querySelector('.creator-card')"
                        )
                        expect(page.locator("#summary")).to_contain_text(
                            "40 artists · 40 images · showing 40"
                        )
                        page.screenshot(path=output / f"paging-end-{width}.png")
                        assert not errors and not failures, (errors, failures)
                        results.append(
                            {
                                "width": width,
                                "height": height,
                                "scenes": ["paging-first", "paging-end"],
                                "errors": errors,
                                "failures": failures,
                            }
                        )
                        page.close()
                        continue
                    expect(page.locator(".creator-card")).to_have_count(1)
                    expect(page.locator(".creator-card")).to_contain_text("FixtureArtist")
                    legacy_ranking = page.request.get(
                        server.base
                        + "/api/history/artists?date=2024-11-03&segment=all&view=discovery"
                    ).json()
                    assert (
                        legacy_ranking["artists"][0]["representative"]["stats"]["reactionCount"]
                        == 18
                    )
                    expect(page.locator("#daySegment")).to_have_value("all")
                    expect(page.locator("#dayView")).to_have_value("discovery")
                    expect(page.locator(".creator-card .image-button img[src]")).to_be_visible()
                    notice = page.get_by_role("button", name="Dismiss this notice", exact=True)
                    if notice.is_visible():
                        notice.click()
                    page.screenshot(path=output / f"saved-gallery-{width}.png")
                    page.reload(wait_until="domcontentloaded")
                    expect(page.locator(".creator-card")).to_contain_text("FixtureArtist")
                    expect(page.locator("#daySegment")).to_have_value("all")
                    assert not errors and not failures, (errors, failures)
                    results.append(
                        {
                            "width": width,
                            "height": height,
                            "scenes": ["gallery", "reload"],
                            "errors": errors,
                            "failures": failures,
                        }
                    )
                    page.close()
                    continue
                if include_hashes:
                    page.set_viewport_size({"width": min(width, 650), "height": height})
                    for suffix, query, totals in (
                        ("archive", "", (5, 4, 80.0, 1, 2, 1, 1)),
                        ("morning", "?date=2026-08-23&segment=morning", (4, 3, 75.0, 1, 1, 1, 0)),
                    ):
                        response = page.goto(server.base + "/api/history/duplicates" + query)
                        assert response is not None and response.ok
                        report = response.json()
                        assert (
                            tuple(
                                report[key]
                                for key in (
                                    "imageCount",
                                    "hashedImages",
                                    "hashCoveragePercent",
                                    "duplicateGroups",
                                    "duplicateUploads",
                                    "crossCreatorGroups",
                                    "crossDayGroups",
                                )
                            )
                            == totals
                        )
                        page.screenshot(
                            path=output / f"hashes-{suffix}-{width}.png",
                            clip={"x": 0, "y": 0, "width": min(width, 650), "height": 180},
                        )
                    assert not errors and not failures
                    results.append(
                        {
                            "width": width,
                            "height": height,
                            "scenes": ["archive", "morning"],
                            "errors": errors,
                            "failures": failures,
                        }
                    )
                    page.close()
                    continue
                page.goto(server.base, wait_until="domcontentloaded")
                expect(page.locator("#welcomeConnect")).to_be_visible()
                page.screenshot(path=output / f"welcome-{width}.png")
                fixtures.install_fixture(page, server.base)
                if calendar is not None:
                    page.route(
                        f"{server.base}/api/history/calendar",
                        lambda route: route.fulfill(json={"days": calendar}),
                    )
                if profile is not None:
                    page.route(
                        f"{server.base}/api/discovery/summary",
                        lambda route: route.fulfill(json=profile),
                    )
                page.reload(wait_until="domcontentloaded")
                expect(page.locator(".creator-card .image-button img[src]").first).to_be_visible()
                if include_calendar:
                    notice = page.get_by_role("button", name="Dismiss this notice", exact=True)
                    if notice.is_visible():
                        notice.click()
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
                    if scene == "gallery" and include_calendar:
                        page.locator("#calendarToggle").click()
                        calendar_panel = page.locator("#calendarPanel")
                        expect(calendar_panel).to_have_attribute("aria-busy", "false")
                        calendar_panel.get_by_role("button", name="Latest saved").click()
                        expect(page.locator("#calendarToggle")).to_contain_text("Nov 3")
                        page.locator("#calendarToggle").click()
                        expect(calendar_panel.locator('[data-date="2024-11-03"]')).to_have_class(
                            re.compile(r"\bsaved\b")
                        )
                        calendar_panel.get_by_role("button", name="Previous month").click()
                        expect(calendar_panel.locator('[data-date="2024-10-12"]')).to_have_class(
                            re.compile(r"\bsaved\b")
                        )
                        expect(calendar_panel.locator('[data-date="2024-10-28"]')).to_have_class(
                            re.compile(r"\bpartial\b")
                        )
                        page.screenshot(path=output / f"calendar-{width}.png")
                        page.keyboard.press("Escape")
                        expect(calendar_panel).to_be_hidden()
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
    profile_modes.add_argument("--gallery-calendar", action="store_true")
    profile_modes.add_argument("--archive-hashes", action="store_true")
    profile_modes.add_argument("--migrated-gallery", action="store_true")
    profile_modes.add_argument("--gallery-paging", action="store_true")
    args = parser.parse_args()
    inventory(args.source.resolve(), args.output.resolve())
    capture(
        args.source.resolve(),
        args.output.resolve(),
        include_fingerprint=args.profile_fingerprint,
        include_reacted_history=args.profile_reacted_tags,
        include_calendar=args.gallery_calendar,
        include_hashes=args.archive_hashes,
        include_migrated_gallery=args.migrated_gallery,
        include_gallery_paging=args.gallery_paging,
    )
