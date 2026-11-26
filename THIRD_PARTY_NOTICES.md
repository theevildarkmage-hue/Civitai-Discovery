# Third-party notices

Runtime dependencies at the foundation are locked in uv.lock. FastAPI, Starlette, Uvicorn, AnyIO, Pydantic and their dependencies retain their respective package notices. The release pipeline must inventory and bundle the applicable notices, including the Python runtime and packaged frontend assets, before P9 acceptance. Build and QA dependencies are not shipped as runtime libraries.

Legacy 3.x was inspected as a behavioral reference. Substantial code reuse must retain its MIT copyright and permission notice and include source provenance. No legacy runtime source is included in the foundation. No new distribution license has been declared.
