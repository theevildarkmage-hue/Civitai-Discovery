from scripts.guard import examine


def test_synthetic_secret() -> None:
    fake = "gh" + "p_" + "x" * 36
    assert examine("example.txt", fake, []) == ["credential token"]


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
