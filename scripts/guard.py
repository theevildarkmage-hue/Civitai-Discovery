"""Fail closed on tracked privacy and source-boundary violations."""

import argparse
import ast
import base64
import binascii
import hashlib
import html
import os
import re
import struct
import subprocess  # noqa: S404
import sys
import unicodedata
import zlib
from collections import Counter
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
PRIVACY = {
    "private key material": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    "credential token": re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[\w]{30,}|sb_secret_[\w-]{12,}|sk-(?:proj-)?[A-Za-z0-9_-]{24,})\b"
    ),
    "literal credential assignment": re.compile(
        r"(?i)\b(?:client_secret|api[_-]?key|access[_-]?token|refresh[_-]?token|"
        r"password|passwd|service_role(?:_key)?)\b[\x22\x27]?\s*[:=]\s*"
        r"([\x22\x27])[A-Za-z0-9+/_.-]{24,1024}\1"
    ),
    "unquoted credential assignment": re.compile(
        r"(?im)^\s*(?:export\s+)?(?:client_secret|api[_-]?key|access[_-]?token|refresh[_-]?token|"
        r"password|passwd|service_role(?:_key)?|secret|token)\s*=\s*"
        r"(?=[A-Za-z0-9_/+.-]{20,1024}\s*$)(?=[A-Za-z0-9_/+.-]*[0-9])"
        r"(?=[A-Za-z0-9_/+.-]*(?-i:[A-Z]))(?=[A-Za-z0-9_/+.-]*(?-i:[a-z]))[A-Za-z0-9_/+.-]+\s*$"
    ),
    "short or generic credential assignment": re.compile(
        r"(?i)\b(?:client_secret|api[_-]?key|access[_-]?token|refresh[_-]?token|secret|token)\b"
        r"[\x22\x27]?\s*[:=]\s*([\x22\x27])(?=[A-Za-z0-9_/+.-]{16,1024}\1)"
        r"(?=[A-Za-z0-9_/+.-]*[0-9])(?=[A-Za-z0-9_/+.-]*(?-i:[A-Z]))"
        r"(?=[A-Za-z0-9_/+.-]*(?-i:[a-z]))[A-Za-z0-9_/+.-]+\1"
    ),
    "JWT-shaped credential": re.compile(
        r"\beyJ[A-Za-z0-9_-]{12,1024}\.eyJ[A-Za-z0-9_-]{12,4096}\.[A-Za-z0-9_-]{24,1024}\b"
    ),
    "private absolute path": re.compile(
        r"(?i)(?:[a-z]:[\\/]+(?:users|documents and settings)[\\/]+|/(?:home|users)/)[\w.@-]+"
    ),
}
EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@([A-Z0-9.-]+\.[A-Z]{2,})\b", re.IGNORECASE)
PUBLIC_EMAIL_HOSTS = frozenset(
    {"users.noreply.github.com", "example.org", "example.com", "example.net"}
)
BASE64_TEXT = re.compile(r"(?<![\w+/\-])[A-Za-z0-9_+/\-]{16,4096}={0,2}(?![\w+/\-])")
HEX_TEXT = re.compile(r"(?<![\w])(?:[A-Fa-f0-9]{2}){6,2048}(?![\w])")
BASE32_TEXT = re.compile(r"(?<![\w])(?i:[A-Z2-7]{12,4096}={0,6})(?![\w])")
BASE85_TEXT = re.compile(r"[A-Za-z0-9!#$%&()*+;<=>?@^_`{|}~\-]{16,4096}")
WRAPPED64 = re.compile(r"(?m)^(?:[A-Za-z0-9_+/\-]{16,128}\r?\n){1,7}[A-Za-z0-9_+/\-]{4,128}={0,2}$")
# Small explicit set of common visual substitutions, not a transliteration dictionary.
HOMOGLYPHS = str.maketrans(
    {
        "а": "a",
        "с": "c",
        "е": "e",
        "і": "i",
        "ј": "j",
        "к": "k",
        "м": "m",
        "о": "o",
        "р": "p",
        "ѕ": "s",
        "т": "t",
        "х": "x",
        "у": "y",
        "α": "a",
        "ο": "o",
        "ν": "v",
    }
)
LOCAL_LIST = "DISCOVERY_PRIVATE_DENYLIST"
LOCAL_LIST_NAME = "discovery-private-denylist.txt"
SOURCE_EXTENSIONS = {".py", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
PRIVATE_ARTIFACT = re.compile(
    r"(?:\.(?:sqlite3?|db)(?:-(?:wal|shm|journal))?|\.(?:log|har|vault|pem|key|pfx|p12|cadapp|owner-proof))$"
)
PRIVATE_STATE = {
    "server.lock",
    "content-controls.json",
    "content-tags.json",
    "content-verified-ratings.json",
    "boot-state.json",
    "settings.json",
    "social-signals.json",
    "capture-schedule.seed",
    "module-revocations.json",
    "module-revocations.mirror.json",
    "module-revocations.initialized",
}
PSEUDONYMOUS = re.compile(r"^[^<>\r\n]+ <[^<>@\s]+@users\.noreply\.github\.com>$")
# GitHub web-flow metadata is not a local author identity or a signature trust decision.
WEB_COMMITTER = "GitHub <noreply" + "@github.com>"
# Exact approved v3 artwork with ancillary provenance removed. No other binary is exempt.
REVIEWED_BINARY = {
    "apps/web-shell/src/discovery-header.png": "131fa1b393321ce42b771d29805e60d3ce8ffff577b27f995efc3f51a4d65c74",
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
    # Git's raw diagnostics may contain private local paths or configuration.
    return subprocess.check_output(  # noqa: S603
        ("git", *args),  # noqa: S607
        cwd=ROOT,
        stderr=subprocess.PIPE,
        timeout=20,
    )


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
    text = path + "\n" + source
    return [
        *text_findings(text),
        *(["private denylist match"] if private_identity_in(text, denylist) else []),
    ]


def text_findings(text: str) -> list[str]:
    findings = [label for label, pattern in PRIVACY.items() if pattern.search(text)]
    if any(match.group(1).lower() not in PUBLIC_EMAIL_HOSTS for match in EMAIL.finditer(text)):
        findings.append("non-pseudonymous email")
    return findings


def normalized(value: str) -> str:
    return "".join(
        char
        for char in unicodedata.normalize("NFKC", value).casefold()
        if unicodedata.category(char) != "Cf"
    )


def private_identity_in(source: str, values: list[str]) -> bool:
    if not values:
        return False
    names = [normalized(value).translate(HOMOGLYPHS) for value in values if value]
    fragments = ["".join(char for char in name if char.isalnum()) for name in names]

    def includes(value: str) -> bool:
        text = normalized(value).translate(HOMOGLYPHS)
        if any(name and name in text for name in names):
            return True
        compact = "".join(char for char in text if char.isalnum())
        return any(len(name) >= 8 and name in compact for name in fragments)

    def utf8(item: bytes) -> str:
        text = item.decode("utf-8")
        return text if text.isprintable() else ""

    def b64(item: str) -> bytes:
        return base64.b64decode(item + "=" * (-len(item) % 4), b"-_", validate=True)

    def scan(text: str, depth: int) -> bool:
        if includes(text):
            return True
        if depth == 0:
            return False
        for transform in (unquote, html.unescape):
            decoded = transform(text)
            if decoded != text and scan(decoded, depth - 1):
                return True
        for pattern, decode in (
            (HEX_TEXT, bytes.fromhex),
            (BASE32_TEXT, lambda s: base64.b32decode(s + "=" * (-len(s) % 8), casefold=True)),
            (BASE64_TEXT, b64),
            (WRAPPED64, lambda s: b64("".join(s.splitlines()))),
            (BASE85_TEXT, base64.b85decode),
        ):
            for match in pattern.finditer(text):
                try:
                    decoded = utf8(decode(match.group()))
                except ValueError, UnicodeError, binascii.Error:
                    continue
                if decoded and scan(decoded, depth - 1):
                    return True
        return False

    return scan(source, 2)


def read_denylist(git_dir: Path, *, required: bool = False, extra: Path | None = None) -> list[str]:
    metadata = git_dir.resolve()
    primary = metadata / "info" / LOCAL_LIST_NAME
    paths = (primary,) if extra is None else (primary, extra)
    entries: set[str] = set()
    for index, path in enumerate(paths):
        if not path.resolve().is_relative_to(metadata) or path.is_symlink():
            raise ValueError("Private list is not a regular local Git metadata file")
        if index == 0 and not path.exists() and not required:
            continue
        lines = {
            normalized(item.strip())
            for item in path.read_text(encoding="utf-8-sig").splitlines()
            if item.strip()
        }
        if index == 0 and required and not lines:
            raise ValueError("Required local list is empty")
        entries.update(lines)
    return sorted(entries)


def denylist() -> list[str]:
    git_dir = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())
    try:
        required = git("config", "--local", "--bool", "--get", "discovery.requirePrivateDenylist")
    except subprocess.CalledProcessError as error:
        if error.returncode != 1:
            raise
        required = b"false"
    extra = os.environ.get(LOCAL_LIST)
    return read_denylist(
        git_dir, required=required.strip() == b"true", extra=Path(extra) if extra else None
    )


def git_objects(raw: bytes) -> Iterable[tuple[bytes, bytes, bytes]]:
    position = 0
    while position < len(raw):
        eol = raw.index(b"\n", position)
        oid, kind, size = raw[position:eol].split()
        end = eol + 1 + int(size)
        if end >= len(raw) or raw[end] != 10:
            raise ValueError("Truncated Git object data")
        yield oid, kind, raw[eol + 1 : end]
        position = end + 1


def history_findings(
    raw: bytes, reachable: set[bytes], values: list[str], hash_bytes: int
) -> Counter[str]:
    findings: Counter[str] = Counter()
    for oid, kind, data in git_objects(raw):
        if kind == b"tree":
            paths = []
            cursor = 0
            while cursor < len(data):
                stop = data.index(b"\x00", cursor)
                _, name = data[cursor:stop].split(b" ", 1)
                paths.append(name.decode("utf-8", errors="replace"))
                cursor = stop + 1 + hash_bytes
            content = "\n".join(paths)
        else:
            content = data.decode("utf-8", errors="replace")
        if private_identity_in(content, values):
            findings["private denylist match in local Git history"] += 1
        elif kind == b"blob" and values and b"\0" in data and len(data) % 2 == 0:
            for encoding in ("utf-16-le", "utf-16-be"):
                if private_identity_in(data.decode(encoding, errors="replace"), values):
                    findings["private denylist match in local Git history"] += 1
                    break
        header, _, message = content.partition("\n\n")
        lines = header.splitlines() if kind in {b"commit", b"tag"} else []
        github_committer = kind == b"commit" and any(line.startswith("gpgsig ") for line in lines)

        def web_flow(line: str, signed: bool = github_committer) -> bool:
            return (
                signed
                and line.startswith("committer ")
                and (line.split(" ", 1)[1].rsplit(" ", 2)[0] == WEB_COMMITTER)
            )

        if oid in reachable:
            # Unreachable synthetic detector fixtures are not publishable refs.
            scanned = (
                "\n".join(line for line in lines if not web_flow(line)) + "\n\n" + message
                if lines
                else content
            )
            for label in text_findings(scanned):
                findings[label + " in reachable Git history"] += 1
        if kind in {b"commit", b"tag"}:
            for line in lines:
                if line.startswith(("author ", "committer ", "tagger ")):
                    identity = line.split(" ", 1)[1].rsplit(" ", 2)[0]
                    if not PSEUDONYMOUS.fullmatch(identity) and not web_flow(line):
                        findings["non-pseudonymous local Git metadata"] += 1
    return findings


def verify_history(values: list[str]) -> int:
    reachable = {
        line.split(b" ", 1)[0]
        for line in git("rev-list", "--objects", "--all", "--reflog", "HEAD").splitlines()
    }
    hash_bytes = {b"sha1": 20, b"sha256": 32}[git("rev-parse", "--show-object-format").strip()]
    findings = history_findings(
        git("cat-file", "--batch-all-objects", "--batch"), reachable, values, hash_bytes
    )
    for ref in git("for-each-ref", "--format=%(refname)").decode("utf-8").splitlines():
        for label in privacy(ref, "", values):
            findings[label + " in local Git refs"] += 1
    paths = git("log", "--all", "--reflog", "HEAD", "--format=", "--name-only", "-z").split(b"\0")
    for path in set(paths) - {b""}:
        name = path.decode("utf-8", errors="replace").strip()
        for label in privacy(name, "", values):
            findings[label + " in local historical paths"] += 1
        if artifact_path(name):
            findings["local runtime or evidence artifact in historical paths"] += 1
    for label, count in sorted(findings.items()):
        print(f"Guard: {label} ({count})", file=sys.stderr)
    if not findings:
        print("Guard: local Git object privacy OK")
    return bool(findings)


def candidates(staged: bool) -> list[str]:
    if staged:
        entries = git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z")
    else:
        entries = git("ls-files", "-z")
    return [x.decode("utf-8") for x in entries.split(b"\x00") if x]


def pixel_only_png(data: bytes) -> bool:
    """The reviewed RGBA header needs no ancillary chunks or trailing bytes."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    pos = 8
    chunks: list[bytes] = []
    while pos + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 12 + size
        if end > len(data) or kind not in (b"IHDR", b"IDAT", b"IEND"):
            return False
        if zlib.crc32(data[pos + 4 : end - 4]) != struct.unpack_from(">I", data, end - 4)[0]:
            return False
        if kind == b"IHDR" and (chunks or size != 13):
            return False
        if kind == b"IEND":
            return size == 0 and end == len(data) and chunks[0:2] == [b"IHDR", b"IDAT"]
        chunks.append(kind)
        pos = end
    return False


def artifact_path(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return bool(
        name in PRIVATE_STATE
        or PRIVATE_ARTIFACT.search(name)
        or name.startswith(
            ("module-revocations.json.retained-", "module-revocations.mirror.json.retained-")
        )
        or any(
            part.lower() in {"runtime-scratch", "package-provenance"}
            or part.lower().startswith(
                (
                    "retained-archive-",
                    "archive-recovery-stage-",
                    "retained-content-tags-",
                )
            )
            for part in PurePosixPath(path).parts[:-1]
        )
    )


def examine(path: str, source: str, values: list[str]) -> list[str]:
    problems = privacy(path, source, values)
    name = PurePosixPath(path).name.lower()
    if name.startswith(".env"):
        problems.append("environment file")
    if artifact_path(path):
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


def inspect_repository() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--history", action="store_true")
    mode.add_argument("--message", type=Path)
    args = parser.parse_args()
    try:
        values = denylist()
        if args.history:
            return verify_history(values)
        if args.message is not None:
            findings = privacy("", args.message.read_text(encoding="utf-8-sig"), values)
            for finding in findings:
                print(f"Guard: {finding} in commit message", file=sys.stderr)
            return bool(findings)
    except OSError, ValueError, KeyError, subprocess.SubprocessError:
        print("Guard: local privacy configuration or input could not be verified", file=sys.stderr)
        return 1
    count = 0
    for path in candidates(args.staged):
        data = git("show", f":{path}") if args.staged else (ROOT / path).read_bytes()
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            if (
                path in REVIEWED_BINARY
                and hashlib.sha256(data).hexdigest() == REVIEWED_BINARY[path]
                and pixel_only_png(data)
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


def main() -> int:
    try:
        return inspect_repository()
    except OSError, SyntaxError, ValueError, KeyError, subprocess.SubprocessError:
        print("Guard: repository verification could not be completed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
