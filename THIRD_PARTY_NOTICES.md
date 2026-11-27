# Third-party notices

Runtime dependencies at the foundation are locked in uv.lock. FastAPI, Starlette, Uvicorn, AnyIO, Pydantic and their dependencies retain their respective package notices. The release pipeline must inventory and bundle the applicable notices, including the Python runtime and packaged frontend assets, before P9 acceptance. Build and QA dependencies are not shipped as runtime libraries.

Legacy 3.x was inspected as a behavioral reference. Substantial code reuse must retain its MIT copyright and permission notice and include source provenance. The identity transport adapts legacy P-256 signing, renewal and verification contracts, and retains the [legacy MIT notice](docs/third-party/civitai-artist-discovery-MIT.txt). The pinned source is the v3.0.2 device_identity.py and cloud_identity.py. No new distribution license has been declared.

The shared SDK playback lifecycle adapts v3.0.2's `static/ui/video.js` watchdog, recovery timing and native resume behavior. The same MIT notice applies.

The header reuses the owner-approved `static/discovery-header.png` from the pinned v3.0.2 reference. Pillow is a development-only dependency for resizing anonymous preview assets and is not a runtime dependency.
