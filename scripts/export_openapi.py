"""Write the API's OpenAPI document to frontend/openapi.json (the source of the TS client types).

No database is needed: the engine is built from a dummy URL and never connects, because
`app.openapi()` only reads the route table. Run it with `cd frontend && npm run gen:api`, which
also regenerates src/api/schema.d.ts. `tests/test_openapi_fresh.py` fails when the committed file
is stale.

    uv run python scripts/export_openapi.py [--out PATH]
"""

import argparse
import json
from pathlib import Path
from typing import Any

from autoworkflows.api.app import create_app
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / "frontend" / "openapi.json"
# Never connected to: build_engine only creates the pool object.
DUMMY_DATABASE_URL = "postgresql+asyncpg://export:export@127.0.0.1:1/export"


def build_openapi() -> dict[str, Any]:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=DUMMY_DATABASE_URL,
        secret_keys=DEV_SECRET_KEYS,
        spa_dist_dir=REPO_ROOT / "frontend" / "no-dist-for-export",
    )
    app = create_app(settings, build_engine(DUMMY_DATABASE_URL))
    return app.openapi()


def render(document: dict[str, Any]) -> str:
    """The exact bytes written to disk. Stable key order keeps diffs small."""
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(build_openapi()), encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
