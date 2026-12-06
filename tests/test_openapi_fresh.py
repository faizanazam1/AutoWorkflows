"""The committed frontend/openapi.json must match what the app generates now.

When this fails, run `cd frontend && npm run gen:api` and commit the result. The frontend types
in src/api/schema.d.ts come from the same file, so `npm run check:api` covers them too.
"""

import importlib.util
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_export_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "export_openapi", REPO_ROOT / "scripts" / "export_openapi.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_openapi_matches_the_app() -> None:
    export = _load_export_script()
    committed = (REPO_ROOT / "frontend" / "openapi.json").read_text(encoding="utf-8")
    assert committed == export.render(export.build_openapi()), (
        "frontend/openapi.json is stale. Run `cd frontend && npm run gen:api`."
    )
