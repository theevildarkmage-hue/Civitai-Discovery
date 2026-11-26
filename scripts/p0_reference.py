"""Use the pinned legacy test harness against an exported source tree, never the active installation."""

import argparse
import importlib
import json
import os
import re
import socket
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

REVISION = "6a4f87afa32cd92d824c54a5af802fdf2d01350b"
TABS = {
    "tabGallery": "gallery",
    "tabTimeMachine": "time",
    "tabDiscovery": "profile",
}


def capture(source: Path, output: Path) -> None:
    if source.resolve() != (Path.cwd() / "artifacts/p0/reference/source").resolve():
        raise ValueError("Run from repository root using the isolated reference export")
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(source / "tests"))
    os.environ["CAD_TEST_REPORT_DIR"] = str(output)
    os.environ["PYTHONUNBUFFERED"] = "1"
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    harness = importlib.import_module("community_harness")
    fixtures = importlib.import_module("v2_visual_baseline")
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
    args = parser.parse_args()
    inventory(args.source.resolve(), args.output.resolve())
    capture(args.source.resolve(), args.output.resolve())
