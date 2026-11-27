"""Local owned-browser startup and full-day projection on synthetic archive records."""

import argparse
import hashlib
import json
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Literal

import httpx
from discovery_core.archive import Archive, Window
from discovery_core.archive_gallery import ArchiveGallery, GalleryWindow
from discovery_core.main import LocalServices
from discovery_core.module_contracts import ModuleCommand
from discovery_core.modules import ModuleRegistry
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path("tests").resolve()))
from conftest import serve  # noqa: E402

ACTIVE = 30_000
CREATORS = 3461
DAY = date(2024, 11, 3)
VIEWPORTS: tuple[tuple[int, int, Literal["dark", "light"]], ...] = (
    (1440, 900, "dark"),
    (768, 1024, "light"),
)


def distributions(values: list[float]) -> dict[str, float | int]:
    return {
        "samples": len(values),
        "medianMs": round(statistics.median(values), 3),
        "p95Ms": round(statistics.quantiles(values, n=20, method="inclusive")[18], 3),
    }


def seed(archive: Archive, unaffected: int) -> None:
    morning = Window.on(DAY, "morning")
    archive.queue((morning,), ratings=(1, 2))
    with archive.write() as db:
        db.execute("UPDATE feeds SET status='complete'")
        db.execute(
            """WITH RECURSIVE seq(id) AS (SELECT 1 UNION ALL SELECT id+1 FROM seq WHERE id<?)
            INSERT INTO metadata(id,created_ms,creator,media_type,rating,thumbnail,availability,
                reactions,model_versions,stats,provenance,observed_at)
            SELECT id, CASE WHEN id<=? THEN 1757000000000+id ELSE ?+id*100 END,
                printf('Creator %04d',id%?), 'image', CASE WHEN id%2=0 THEN 1 ELSE 2 END,
                NULL,'available',id%127,'[]','{}','startup-fixture',1 FROM seq""",
            (unaffected + ACTIVE, unaffected, morning.start_ms - unaffected * 100, CREATORS),
        )
        db.execute("ANALYZE")


def selected_sql_work(path: Path) -> int:
    """Count actual VM instruction batches for the whole gallery projection."""
    ticks = 0

    def progress() -> int:
        nonlocal ticks
        ticks += 1
        return 0

    class MeasuredArchive(Archive):
        @contextmanager
        def connection(self) -> Iterator[sqlite3.Connection]:
            with super().connection() as db:
                db.set_progress_handler(progress, 1000)
                yield db

    probe = MeasuredArchive(path)
    ticks = 0
    page = ArchiveGallery(probe).popular(
        GalleryWindow(DAY, "morning"), ["PG", "PG-13"], 0, False, retain_order=True
    )
    assert isinstance(page["counts"], dict) and page["counts"]["images"] == ACTIVE
    assert ticks
    return ticks * 1000


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inactive", type=int, default=1_000_000)
    options = parser.parse_args()
    if not 1000 <= options.inactive <= 10_000_000:
        parser.error("Select a bounded synthetic corpus size.")
    outputs = Path("artifacts/foundation/gallery-startup")
    outputs.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=outputs))
    root = run / "data"
    archive = Archive(root / "archive.sqlite")
    seed(archive, options.inactive)
    manifest = root / "modules/daily-gallery/app.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(Path("modules/daily-gallery/app.json").read_bytes())

    def registry(services: LocalServices) -> ModuleRegistry:
        modules = ModuleRegistry(
            root, services.settings, services.recovery, lambda _: [], ArchiveGallery(archive)
        )
        app = modules.packages["daily-gallery"]
        modules.apply(
            ModuleCommand.model_validate(
                {"app": app.id, "op": "enable", "permissions": tuple(app.permissions)}
            )
        )
        return modules

    opened = time.perf_counter()
    initial, warm, pinned = [], [], []
    with (
        contextmanager(serve)(
            root, fixtures=True, fixture_owner=615, module_factory=registry, snapshot_web=True
        ) as app,
        httpx.Client(base_url=app.url, headers=app.headers, timeout=5.0, trust_env=False) as api,
        sync_playwright() as playwright,
    ):
        server_ms = (time.perf_counter() - opened) * 1000
        browser = playwright.chromium.launch(args=["--disable-gpu-compositing"])
        failures: list[str] = []
        for width, height, theme in VIEWPORTS:
            page = browser.new_page(
                viewport={"width": width, "height": height},
                extra_http_headers=app.headers,
                color_scheme=theme,
            )
            page.on("pageerror", lambda error: failures.append(error.message))
            page.add_init_script(
                "sessionStorage.setItem('discovery-page','apps'); sessionStorage.setItem('discovery-app','daily-gallery');"
            )
            started = time.perf_counter()
            page.goto(app.url, wait_until="domcontentloaded")
            expect(page.locator(".artist-card")).to_have_count(12, timeout=10_000)
            initial.append((time.perf_counter() - started) * 1000)
            page.screenshot(path=run / f"gallery-{theme}-{width}.png")
            page.close()
        browser.close()
        scope = {"app_id": "daily-gallery", "day": DAY.isoformat(), "segment": "morning"}
        for _ in range(24):
            started = time.perf_counter()
            result = api.get("/api/app-gallery", params={**scope, "preserve_order": "true"})
            fresh = result.json()
            warm.append((time.perf_counter() - started) * 1000)
            assert result.is_success and len(fresh["cards"]) == 12
            assert fresh["counts"]["artists"] == CREATORS and fresh["counts"]["images"] == ACTIVE
            assert "archiveOrder" not in fresh
            started = time.perf_counter()
            result = api.get(
                "/api/app-gallery",
                params={**scope, "offset": "12", "page_order": fresh["pageOrder"]},
            )
            pinned.append((time.perf_counter() - started) * 1000)
            assert result.is_success and len(result.json()["cards"]) == 12
        assert not failures
        wall_before, process_before = time.perf_counter(), time.process_time()
        time.sleep(2)
        idle_fraction = (
            100 * (time.process_time() - process_before) / (time.perf_counter() - wall_before)
        )
    morning = Window.on(DAY, "morning")
    with archive.connection() as db:
        plan = [
            row[3]
            for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT id, creator FROM metadata WHERE rating IN (1,2) AND created_ms>=? AND created_ms<? AND availability='available'",
                (morning.start_ms, morning.end_ms),
            )
        ]
        assert any("SEARCH metadata" in row and "created_ms" in row for row in plan)
    data = {
        "platform": platform.system(),
        "machine": platform.machine(),
        "sqlite": sqlite3.sqlite_version,
        "recordCount": options.inactive + ACTIVE,
        "visibleDayWorks": ACTIVE,
        "visibleDayCreators": CREATORS,
        "shellIndexDigest": hashlib.sha256(
            (root / "built-shell/index.html").read_bytes()
        ).hexdigest(),
        "serverHarnessOpenMs": round(server_ms, 3),
        "coldBrowserFirstCardsMs": [round(value, 3) for value in initial],
        "warmInitialHttp": distributions(warm),
        "warmPinnedHttp": distributions(pinned),
        "idleProcessPctOneCore": round(idle_fraction, 4),
        "timePrefixPlan": plan,
        "approximateGallerySqliteInstructions": selected_sql_work(archive.path),
    }
    (run / "result.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(json.dumps(data))


if __name__ == "__main__":
    main()
