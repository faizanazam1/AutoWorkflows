"""Database roles aw_api and aw_engine, and the app_now() clock function (ADR-0005, ADR-0008).

Roles are cluster-wide. Passwords come from AW_API_DB_PASSWORD / AW_ENGINE_DB_PASSWORD and
are applied on every upgrade, so a changed password takes effect on the next migrate.
Downgrade drops app_now() only; the roles are left in place.

Revision ID: 0002_roles_and_clock
Revises: 0001_baseline
Create Date: 2026-12-06

"""

import os
from collections.abc import Sequence

from alembic import op
from sqlalchemy import Connection, text

revision: str = "0002_roles_and_clock"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

API_ROLE = "aw_api"
ENGINE_ROLE = "aw_engine"


def _sql_literal(value: str) -> str:
    # Standard-conforming strings are on by default, so doubling quotes is enough.
    return "'" + value.replace("'", "''") + "'"


# Attributes each role must end up with, besides LOGIN and its password. Only those that differ
# are named in ALTER ROLE: a database owner that is not a superuser (a hosted database such as
# Neon, ADR-0016) may not name SUPERUSER at all, even to keep it off, and needs the attribute
# itself to change BYPASSRLS or CREATEDB. Fresh roles already have every attribute off.
_ATTRIBUTES = {
    "rolsuper": "SUPERUSER",
    "rolcreatedb": "CREATEDB",
    "rolcreaterole": "CREATEROLE",
    "rolbypassrls": "BYPASSRLS",
}


def _reconcile_role(bind: Connection, role: str, password: str, *, bypassrls: bool) -> None:
    current = (
        bind.execute(
            text(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolbypassrls FROM pg_roles "
                "WHERE rolname = :role"
            ),
            {"role": role},
        )
        .mappings()
        .one()
    )
    wanted = {"rolsuper": False, "rolcreatedb": False, "rolcreaterole": False}
    wanted["rolbypassrls"] = bypassrls
    changes = [
        keyword if wanted[column] else f"NO{keyword}"
        for column, keyword in _ATTRIBUTES.items()
        if bool(current[column]) != wanted[column]
    ]
    # Password literals go through exec_driver_sql so SQLAlchemy does not parse ':' in them.
    bind.exec_driver_sql(
        f"ALTER ROLE {role} WITH LOGIN {' '.join(changes)} PASSWORD {_sql_literal(password)}"
    )


def upgrade() -> None:
    api_password = os.environ.get("AW_API_DB_PASSWORD", "aw_api_dev")
    engine_password = os.environ.get("AW_ENGINE_DB_PASSWORD", "aw_engine_dev")
    bind = op.get_bind()

    # Create the roles if missing. Attributes and password are then reconciled on every run.
    op.execute(
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{API_ROLE}') THEN
            CREATE ROLE {API_ROLE};
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ENGINE_ROLE}') THEN
            CREATE ROLE {ENGINE_ROLE};
          END IF;
        END
        $$
        """
    )
    _reconcile_role(bind, API_ROLE, api_password, bypassrls=False)
    _reconcile_role(bind, ENGINE_ROLE, engine_password, bypassrls=True)

    op.execute(f"GRANT USAGE ON SCHEMA public TO {API_ROLE}, {ENGINE_ROLE}")
    # Default privileges apply to objects the migration user creates later, so this must
    # come before any table, sequence or function is created below.
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {API_ROLE}, {ENGINE_ROLE}"
    )
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT USAGE, SELECT ON SEQUENCES TO {API_ROLE}, {ENGINE_ROLE}"
    )
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT EXECUTE ON FUNCTIONS TO {API_ROLE}, {ENGINE_ROLE}"
    )

    # Returns the fake instant when the connection set app.fake_now (tests only),
    # otherwise the real clock. missing_ok=true makes an unset setting read as NULL.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app_now() RETURNS timestamptz
        LANGUAGE sql VOLATILE AS $$
          SELECT COALESCE(
            NULLIF(current_setting('app.fake_now', true), '')::timestamptz,
            clock_timestamp()
          )
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app_now()")
