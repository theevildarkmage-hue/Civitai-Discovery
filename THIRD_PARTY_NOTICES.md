# Third-party notices

Runtime dependencies at the foundation are locked in uv.lock. FastAPI, Starlette, Uvicorn, AnyIO, Pydantic and their dependencies retain their respective package notices. The release pipeline must inventory and bundle the applicable notices, including the Python runtime and packaged frontend assets, before P9 acceptance. Build and QA dependencies are not shipped as runtime libraries.

Legacy 3.x was inspected as a behavioral reference. Substantial code reuse must retain its MIT copyright and permission notice and include source provenance. The identity transport adapts legacy P-256 signing, renewal and verification contracts, and retains the [legacy MIT notice](docs/third-party/civitai-artist-discovery-MIT.txt). The pinned source is the v3.0.2 device_identity.py and cloud_identity.py. No new distribution license has been declared.

The shared SDK playback lifecycle adapts v3.0.2's `static/ui/video.js` watchdog, recovery timing and native resume behavior. The same MIT notice applies.

The header reuses the owner-approved `static/discovery-header.png` from the pinned v3.0.2 reference. Pillow is used for development imagery and is also included in the optional Windows notification-area runtime. The base runtime does not require it. Retain the applicable Pillow and pystray notices in the native distribution inventory.

## Public source and native distribution

The public-source candidate contains dependency declarations and lockfiles rather than third-party runtime binaries, development dependencies, browser downloads or test artifacts. The v3 MIT notice applies to inherited material. It does not designate the license of all new v4 work or independently grant rights in third-party artwork or marks. The v4 outbound license has not been selected.

| Material | Scope and obligation |
| --- | --- |
| v3 code and artwork provenance | The retained license matches the pinned v3 license, and the checked-in header matches the pinned v3 asset. Retain the license and attribution for inherited material. Confirm public redistribution rights for artwork if not already covered by its provenance. [Pinned v3 license](https://github.com/theevildarkmage-hue/Civitai-Artist-Discovery/blob/6a4f87afa32cd92d824c54a5af802fdf2d01350b/LICENSE). |
| Python base runtime | Locked libraries report MIT, MIT-0, BSD, Apache-2.0, PSF-2.0 or equivalent permissive terms, with certifi under MPL-2.0. Keep the package-specific notices rather than replacing them with a project license. Include the applicable notices and source availability information for MPL-covered material when redistributing it. [MPL 2.0](https://www.mozilla.org/en-US/MPL/2.0/). |
| Optional Windows runtime | Pillow reports MIT-CMU. The locked pystray release uses LGPL v3. Merely declaring an extra is different from shipping a frozen copy. A binary containing pystray needs a reviewed LGPL compliance approach, not just a mention in this file. [Pinned pystray terms](https://github.com/moses-palmer/pystray/blob/v0.19.5/COPYING). |
| Build and QA tools | The npm lock contains only development entries, including MPL-2.0 Lightning CSS variants. The Python QA environment includes MPL-2.0 pathspec. PyInstaller is a separately pinned build tool whose bundling exception does not waive dependency terms. Do not distribute development tooling as part of the preview. Review any code embedded in a released frontend bundle. [PyInstaller license and exception](https://pyinstaller.org/en/stable/license.html). |
| Native runtime components | Review actual bundle contents, including the interpreter, SQLite, compiled-library dependencies, main app and browser assets. Carry forward notices and any applicable source or replacement requirements before distribution. [CPython license](https://docs.python.org/3/license.html) and [SQLite copyright](https://www.sqlite.org/copyright.html). |

The local native test ZIPs are **not release artifacts**. The [pre-GitHub audit](docs/audits/PRE_GITHUB_AUDIT.md) records the licensing review and outstanding public approval.
