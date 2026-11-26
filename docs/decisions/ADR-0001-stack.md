# ADR-0001 — Application stack

Status: accepted for implementation, subject to the measured phase gates. Evaluation date: 2026-11-26.

Use CPython 3.14, FastAPI with Uvicorn (one worker per installation), Pydantic validation, and the standard sqlite3 driver. Use named versioned SQL migrations inside the data layer, transactional when SQLite permits. Keep SQLite access on bounded connections with serialized writes and explicit WAL/busy policy. Use a TypeScript browser shell with Vite and standard CSS; start with native DOM primitives and typed renderers. Neither core routing nor SDK contracts should depend on a UI framework. Publish JSON Schema contracts and generate or verify both language bindings. Python Playwright and pytest support regression porting. Use uv lockfiles, Ruff and mypy, npm lockfiles and the TypeScript checker.

| Candidate | Maintainability 35 | Performance 25 | Install 20 | Contributor ease 15 | Ecosystem 5 | Weighted / 5 |
|---|---:|---:|---:|---:|---:|---:|
| Python / FastAPI | 5 | 3 | 4 | 5 | 5 | 4.30 |
| TypeScript / Fastify 5 | 4 | 4 | 3 | 5 | 5 | 4.00 |
| Go / net/http | 3 | 5 | 5 | 3 | 4 | 3.95 |

Scores are engineering judgments, not benchmarks. Python wins on adapting tested capture and identity logic in place and avoiding a replacement SQLite API. Synchronous DB and CPU work must not run on ASGI's event loop. Fastify gives good schema validation and one language, but a synchronous Node SQLite path still needs isolation, and native packaging has more constraints with SEA and native addons. Go has strong startup and native distribution, but requires a larger behavior rewrite and a choice between CGO cross-build friction and the third-party C-Go SQLite port. The maintained Fastify line and supported Go release window were reviewed, not rejected as obsolete.

React provides a broad component ecosystem but introduces a renderer and lifecycle model before the shell needs them. Preact is a credible lightweight fallback if tab state and reusable components outgrow the initial DOM shell. Official modules can independently choose compatible renderers within the same capability contract. Browser sandboxing is a trust boundary, never provided by TypeScript, React, or Preact. Prefer declarative jobs and screen capabilities if arbitrary module JavaScript cannot meet P5 isolation gates.

For native builds use PyInstaller one-directory on the respective Windows/Linux runners, including browser assets and frozen dependencies. Do not depend on a system Python. Linux must target an explicitly tested glibc baseline. Docker runs the same core as a non-root service with a writable persistent volume and separately mounted secrets. Windows DPAPI and portable/container vault custody are separate deployment designs. Build on each target OS, scan dependency licenses, ship bundled notices and test on clean machines. Do not treat browser tooling as runtime or promise ARM64 until its matrix passes. No framework or driver upgrade is accepted merely by being newer.

Sources consulted: [CPython lifecycle](https://devguide.python.org/versions/), [FastAPI releases](https://fastapi.tiangolo.com/release-notes/), [Fastify LTS](https://fastify.dev/docs/latest/Reference/LTS/), [Node lifecycle](https://github.com/nodejs/Release), [Node SQLite](https://nodejs.org/api/sqlite.html), [Node SEA](https://nodejs.org/api/single-executable-applications.html), [Go support window](https://go.dev/doc/devel/release), [Go SQLite](https://pkg.go.dev/modernc.org/sqlite), [Python sqlite3](https://docs.python.org/3/library/sqlite3.html), [PyInstaller](https://pyinstaller.org/en/stable/), [React](https://react.dev/versions), [Preact](https://preactjs.com/guide/v10/getting-started/), [Playwright](https://playwright.dev/python/docs/intro).
