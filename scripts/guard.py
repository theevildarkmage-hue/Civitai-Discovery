"""Fail closed on tracked privacy and source-boundary violations."""

import argparse
import ast
import hashlib
import os
import re
import subprocess  # noqa: S404
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PRIVACY = {
    "private key material": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "credential token": re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[\w]{30,}|sb_secret_[\w-]{12,}|sk-(?:proj-)?[A-Za-z0-9_-]{24,})\b"
    ),
    "private absolute path": re.compile(
        r"(?i)(?:[a-z]:[\\/]+(?:users|documents and settings)[\\/]+|/(?:home|users)/)[\w.@-]+"
    ),
    "non-pseudonymous email": re.compile(
        r"(?i)\b[A-Z0-9._%+-]+@(?!users\.noreply\.github\.com\b|example\.(?:org|com|net)\b)[A-Z0-9.-]+\.[A-Z]{2,}\b"
    ),
}
LOCAL_LIST = "DISCOVERY_PRIVATE_DENYLIST"
SOURCE_EXTENSIONS = {".py", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
PRIVATE_ARTIFACT = re.compile(
    r"(?:\.(?:sqlite3?|db)(?:-(?:wal|shm|journal))?|\.(?:log|har|vault|pem|key|pfx|p12|cadapp))$"
)
PRIVATE_STATE = {
    "server.lock",
    "content-controls.json",
    "content-tags.json",
    "content-verified-ratings.json",
    "boot-state.json",
}
PSEUDONYMOUS = re.compile(r"^[^<>\r\n]+ <[^<>@\s]+@users\.noreply\.github\.com>$")
# Exact approved v3 artwork, inspected for PNG metadata. No other binary is exempt.
REVIEWED_BINARY = {
    "apps/web-shell/src/discovery-header.png": "987d15db1efa6d3bf37a0150d0f57a35cb782134672c2fea0c9115ffd9eee0ec",
}
IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?|\brequire\s*\(\s*)['"]([^'"]+)['"]""")
ARTWORK_DOM = re.compile(
    r"""(?:className\s*=\s*['"]artist-(?:card|stage|preview|progress)|dataset\.sdkComponent\s*=\s*['"]artwork-card)"""
)
VIDEO_DOM = re.compile(r"""(?:\bcreateElement\s*\(\s*['"]video['"]|<video(?:\s|>))""", re.I)
TRANSPORT = re.compile(r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource)\s*\(")
FORBIDDEN_ALIASES = {
    "discovery_core": "core",
    "@discovery/core": "core",
    "@discovery/web-shell": "shell",
    "@discovery/sdk": "sdk",
    "@discovery/contracts": "contracts",
}
APPROVED = {
    "core": {"core", "contracts"},
    "shell": {"shell", "contracts", "sdk", "design-system"},
    "sdk": {"sdk", "contracts"},
    "contracts": {"contracts"},
    "design-system": {"design-system", "contracts"},
    "module": {"contracts", "sdk", "design-system"},
}


def git(*args: str) -> bytes:
    return subprocess.check_output(("git", *args), cwd=ROOT, timeout=20)  # noqa: S603, S607


def zone(name: str) -> tuple[str, str] | None:
    parts = PurePosixPath(name).parts
    if len(parts) < 2:
        return None
    group, package = parts[:2]
    if group == "modules":
        return ("module", package)
    if group == "apps" and package in {"core-server", "web-shell"}:
        return ({"core-server": "core", "web-shell": "shell"}[package], package)
    if group == "packages" and package in {"contracts", "sdk", "design-system"}:
        return (package, package)
    if parts[:2] == ("templates", "module"):
        return ("module", "template")
    return None


def targets(path: str, source: str) -> Iterable[str]:
    if path.endswith(".py"):
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                yield from (name.name for name in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                yield node.module
    elif PurePosixPath(path).suffix in SOURCE_EXTENSIONS:
        yield from IMPORT.findall(source)


def imported_zone(path: str, target: str) -> tuple[str, str] | None:
    if target.startswith("."):
        absolute = (ROOT / path).parent.joinpath(target).resolve()
        if not absolute.is_relative_to(ROOT):
            return ("external-path", "")
        return zone(absolute.relative_to(ROOT).as_posix())
    for prefix, layer in FORBIDDEN_ALIASES.items():
        if target == prefix or target.startswith((prefix + "/", prefix + ".")):
            return (layer, "")
    return None


def architecture(path: str, source: str) -> list[str]:
    origin = zone(path)
    if origin is None:
        return []
    violations = []
    for target in targets(path, source):
        layer = imported_zone(path, target)
        if layer and layer != origin and layer[0] not in APPROVED[origin[0]]:
            violations.append("forbidden dependency direction")
    if PurePosixPath(path).suffix in SOURCE_EXTENSIONS:
        if ARTWORK_DOM.search(source) and path != "packages/sdk/src/artwork-card.ts":
            violations.append("artwork card DOM outside shared SDK")
        if origin[0] in {"sdk", "module"} and TRANSPORT.search(source):
            violations.append("unbrokered SDK or module transport")
    if (
        PurePosixPath(path).suffix in SOURCE_EXTENSIONS | {".html"}
        and origin[0] in {"shell", "core", "module"}
        and VIDEO_DOM.search(source)
    ):
        violations.append("video player outside shared SDK")
    return violations


def privacy(path: str, source: str, denylist: list[str]) -> list[str]:
    return [
        *(label for label, pattern in PRIVACY.items() if pattern.search(path + "\n" + source)),
        *(
            "private denylist match"
            for value in denylist
            if value.casefold() in (path + "\n" + source).casefold()
        ),
    ]


def denylist() -> list[str]:
    name = os.environ.get(LOCAL_LIST)
    if name is None:
        return []
    path = Path(name).resolve()
    if path.is_relative_to(ROOT) and not path.is_relative_to(ROOT / ".git"):
        raise ValueError("Keep the local denylist outside tracked project files.")
    return [item.strip() for item in path.read_text(encoding="utf-8").splitlines() if item.strip()]


def candidates(staged: bool) -> list[str]:
    if staged:
        entries = git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z")
    else:
        entries = git("ls-files", "-z")
    return [x.decode("utf-8") for x in entries.split(b"\x00") if x]


def examine(path: str, source: str, values: list[str]) -> list[str]:
    problems = privacy(path, source, values)
    name = PurePosixPath(path).name.lower()
    if name.startswith(".env"):
        problems.append("environment file")
    if name in PRIVATE_STATE or PRIVATE_ARTIFACT.search(name):
        problems.append("local runtime or evidence artifact")
    return problems + architecture(path, source)


def valid_staged_identity(name: str, email: str, identity: str, values: list[str]) -> bool:
    """The commit must use the explicit repository identity, not a global fallback."""
    expected = f"{name} <{email}>"
    return (
        name == name.strip()
        and bool(name)
        and PSEUDONYMOUS.fullmatch(expected) is not None
        and identity == expected
        and not privacy("", identity, values)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    args = parser.parse_args()
    values = denylist()
    count = 0
    for path in candidates(args.staged):
        data = git("show", f":{path}") if args.staged else (ROOT / path).read_bytes()
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            if (
                path in REVIEWED_BINARY
                and hashlib.sha256(data).hexdigest() == REVIEWED_BINARY[path]
                and not privacy(path, "", values)
            ):
                continue
            count += 1
            print("Guard: tracked non-text file requires review", file=sys.stderr)
            continue
        for finding in examine(path, content, values):
            # Do not print the offending path or value because either can contain private data.
            count += 1
            print(f"Guard: {finding}", file=sys.stderr)
    for identity in git("log", "--format=%an <%ae>%n%cn <%ce>").decode("utf-8").splitlines():
        if not PSEUDONYMOUS.fullmatch(identity) or privacy("", identity, values):
            count += 1
            print("Guard: non-pseudonymous commit metadata", file=sys.stderr)
    if args.staged:
        try:
            name = git("config", "--local", "--get", "user.name").decode("utf-8").rstrip("\r\n")
            email = git("config", "--local", "--get", "user.email").decode("utf-8").rstrip("\r\n")
            for role in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
                actual = git("var", role).decode("utf-8").strip().rsplit(" ", 2)[0]
                if not valid_staged_identity(name, email, actual, values):
                    count += 1
                    print(
                        "Guard: pending identity differs from the repository pseudonym",
                        file=sys.stderr,
                    )
        except subprocess.CalledProcessError:
            count += 1
            print("Guard: explicit repository pseudonymous identity is required", file=sys.stderr)
    if not count:
        print("Guard: tracked privacy, identity and dependency boundaries OK")
    return int(count > 0)


if __name__ == "__main__":
    sys.exit(main())
