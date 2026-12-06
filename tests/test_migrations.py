from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.harness.database import TestDatabase

REPO_ROOT = Path(__file__).resolve().parent.parent


def _config(url: str | None = None) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    if url is not None:
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def test_baseline_is_the_only_head() -> None:
    script = ScriptDirectory.from_config(_config())
    assert script.get_heads() == ["0003_workspaces_memberships"]


def test_upgrade_head_runs_cleanly(db: TestDatabase) -> None:
    # The clone is already migrated from the template; running again must be a clean no-op.
    command.upgrade(_config(db.owner_url), "head")
