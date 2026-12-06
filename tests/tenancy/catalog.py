"""Catalog checker for tenant tables, read from pg_catalog after migrations.

check_tenant_catalog returns a list of problems, one string each, naming the table and the
missing property. An empty list means every non-allowlisted table in schema public is a
properly isolated tenant table. The guard test asserts the list is empty; the scratch-table
test uses the same function to prove that it catches a single-column tenant foreign key.
"""

from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.tenancy.registry import TENANT_ROW_FACTORIES, TENANT_TABLE_ALLOWLIST

WORKSPACE_COLUMN = "workspace_id"

_TABLES_SQL = text(
    """
    SELECT c.relname AS name, c.relrowsecurity AS rls, c.relforcerowsecurity AS forced
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
    ORDER BY c.relname
    """
)

_COLUMNS_SQL = text(
    """
    SELECT c.relname AS table_name, a.attname AS column_name, a.attnotnull AS not_null
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND a.attnum > 0 AND NOT a.attisdropped
    """
)

_POLICIES_SQL = text(
    """
    SELECT tablename AS table_name, policyname AS policy_name
    FROM pg_policies
    WHERE schemaname = 'public'
    """
)

# Column lists are returned in constraint order, so positions can be compared.
_CONSTRAINTS_SQL = text(
    """
    SELECT
      src.relname AS table_name,
      con.conname AS constraint_name,
      con.contype::text AS kind,
      ARRAY(
        SELECT a.attname
        FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
        ORDER BY k.ord
      ) AS columns,
      ref.relname AS ref_table,
      ARRAY(
        SELECT a.attname
        FROM unnest(con.confkey) WITH ORDINALITY AS k(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.attnum
        ORDER BY k.ord
      ) AS ref_columns
    FROM pg_constraint con
    JOIN pg_class src ON src.oid = con.conrelid
    JOIN pg_namespace n ON n.oid = src.relnamespace
    LEFT JOIN pg_class ref ON ref.oid = con.confrelid
    WHERE n.nspname = 'public' AND con.contype IN ('p', 'u', 'f')
    """
)


@dataclass(frozen=True)
class Constraint:
    table: str
    name: str
    kind: str  # 'p' primary key, 'u' unique, 'f' foreign key
    columns: tuple[str, ...]
    ref_table: str | None
    ref_columns: tuple[str, ...]


@dataclass
class Catalog:
    tables: dict[str, tuple[bool, bool]] = field(default_factory=dict)  # name -> (rls, forced)
    columns: dict[str, dict[str, bool]] = field(default_factory=dict)  # table -> col -> not_null
    policies: dict[str, list[str]] = field(default_factory=dict)  # table -> policy names
    constraints: list[Constraint] = field(default_factory=list)


async def read_catalog(conn: AsyncConnection) -> Catalog:
    catalog = Catalog()
    for row in (await conn.execute(_TABLES_SQL)).mappings():
        catalog.tables[row["name"]] = (row["rls"], row["forced"])
    for row in (await conn.execute(_COLUMNS_SQL)).mappings():
        catalog.columns.setdefault(row["table_name"], {})[row["column_name"]] = row["not_null"]
    for row in (await conn.execute(_POLICIES_SQL)).mappings():
        catalog.policies.setdefault(row["table_name"], []).append(row["policy_name"])
    catalog.constraints = [
        Constraint(
            table=row["table_name"],
            name=row["constraint_name"],
            kind=row["kind"],
            columns=tuple(row["columns"]),
            ref_table=row["ref_table"],
            ref_columns=tuple(row["ref_columns"]),
        )
        for row in (await conn.execute(_CONSTRAINTS_SQL)).mappings()
    ]
    return catalog


async def tenant_table_names(conn: AsyncConnection) -> list[str]:
    """Every table in schema public that is not on the allowlist, sorted."""
    catalog = await read_catalog(conn)
    return [name for name in sorted(catalog.tables) if name not in TENANT_TABLE_ALLOWLIST]


def _unique_key_sets(catalog: Catalog, table: str) -> list[set[str]]:
    return [
        set(c.columns) for c in catalog.constraints if c.table == table and c.kind in ("p", "u")
    ]


def _check_table(catalog: Catalog, table: str) -> list[str]:
    problems: list[str] = []
    columns = catalog.columns.get(table, {})
    if WORKSPACE_COLUMN not in columns:
        problems.append(f"{table}: missing column {WORKSPACE_COLUMN}")
    elif not columns[WORKSPACE_COLUMN]:
        problems.append(f"{table}: column {WORKSPACE_COLUMN} is nullable (must be NOT NULL)")

    rls, forced = catalog.tables[table]
    if not rls:
        problems.append(f"{table}: row level security is not enabled")
    if not forced:
        problems.append(f"{table}: row level security is not forced")
    if not catalog.policies.get(table):
        problems.append(f"{table}: no RLS policy")

    if {WORKSPACE_COLUMN, "id"} not in _unique_key_sets(catalog, table):
        problems.append(f"{table}: no UNIQUE or PRIMARY KEY on exactly ({WORKSPACE_COLUMN}, id)")

    if table not in TENANT_ROW_FACTORIES:
        problems.append(
            f"{table}: no row factory in TENANT_ROW_FACTORIES (tests/tenancy/registry.py)"
        )
    return problems


def _check_foreign_keys(catalog: Catalog, table: str) -> list[str]:
    problems: list[str] = []
    for con in catalog.constraints:
        if con.table != table or con.kind != "f" or con.ref_table is None:
            continue
        if con.ref_table in TENANT_TABLE_ALLOWLIST:
            continue
        ref = con.ref_table
        local = list(con.columns)
        remote = list(con.ref_columns)
        if WORKSPACE_COLUMN not in local:
            problems.append(
                f"{table}: foreign key {con.name} to {ref} is not composite: "
                f"{WORKSPACE_COLUMN} missing on the {table} side"
            )
            continue
        index = local.index(WORKSPACE_COLUMN)
        if index >= len(remote) or remote[index] != WORKSPACE_COLUMN:
            problems.append(
                f"{table}: foreign key {con.name} to {ref} is not composite: "
                f"{WORKSPACE_COLUMN} is not in the same position on the {ref} side"
            )
    return problems


async def check_tenant_catalog(conn: AsyncConnection) -> list[str]:
    """Return a problem string for every broken tenant-table property. Empty means clean."""
    catalog = await read_catalog(conn)
    problems: list[str] = []
    for table in sorted(catalog.tables):
        if table in TENANT_TABLE_ALLOWLIST:
            continue
        problems.extend(_check_table(catalog, table))
        problems.extend(_check_foreign_keys(catalog, table))
    return problems
