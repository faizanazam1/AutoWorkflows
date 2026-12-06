"""Body Workflow pinning at publish (ADR-0009, spec "Body Workflows", ticket 51).

Publishing a Workflow (and creating a test Version) resolves each Body Workflow reference to that
Workflow's active published Version, and stores the map node_key -> version id in the new
Version's `body_versions`. The references are checked here, with the database:

  - the Body Workflow exists in this Workspace (body_not_found),
  - it is not archived (body_archived) and has a published Version (body_not_published),
  - it is not this Workflow, and no pinned chain leads back to it (body_cycle),
  - no body is deeper than MAX_BODY_DEPTH levels below the root (body_too_deep).

The root is level 0, its bodies are level 1, and so on. A chain root -> L1 -> L2 -> L3 is allowed;
one more level is not.

Runs are not checked again: they read what was pinned. Child Runs never reach this module.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.problems import ProblemError
from autoworkflows.domain.graph import Graph
from autoworkflows.domain.validation import NodeCatalog
from autoworkflows.infra.schema import workflow_versions, workflows

MAX_BODY_DEPTH = 3


@dataclass(frozen=True)
class _Reference:
    node_key: str
    node_index: int
    pointer: str
    workflow_id: uuid.UUID


def _config_value(config: dict[str, Any], pointer: str) -> Any:
    """The value at a JSON pointer of a config object; None when the path is absent."""
    value: Any = config
    for part in pointer.split("/")[1:]:
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _references(graph: Graph, catalog: NodeCatalog) -> list[_Reference]:
    found: list[_Reference] = []
    for index, node in enumerate(graph.nodes):
        info = catalog.lookup(node.type, node.type_version)
        if info is None:
            continue
        for pointer in info.body_workflow_fields:
            raw = _config_value(node.config, pointer)
            try:
                workflow_id = uuid.UUID(str(raw))
            except ValueError:
                # A malformed id is an invalid_config error from validation, not a reference.
                continue
            found.append(_Reference(node.key, index, pointer, workflow_id))
    return found


def _error(index: int, pointer: str, node_key: str, code: str, message: str) -> dict[str, str]:
    return {
        "path": f"/nodes/{index}/config{pointer}",
        "code": code,
        "message": message,
        "node_key": node_key,
    }


async def _chain_code(
    conn: AsyncConnection,
    *,
    root_workflow_id: uuid.UUID,
    version_id: uuid.UUID,
    level: int,
    memo: dict[uuid.UUID, tuple[uuid.UUID, dict[str, str]]],
) -> str | None:
    """The first problem below a pinned body Version, or None. `level` is this Version's depth."""
    if level > MAX_BODY_DEPTH:
        return "body_too_deep"
    if version_id not in memo:
        row = (
            await conn.execute(
                select(workflow_versions.c.workflow_id, workflow_versions.c.body_versions).where(
                    workflow_versions.c.id == version_id
                )
            )
        ).one()
        memo[version_id] = (row.workflow_id, dict(row.body_versions or {}))
    workflow_id, bodies = memo[version_id]
    if workflow_id == root_workflow_id:
        return "body_cycle"
    for child in bodies.values():
        code = await _chain_code(
            conn,
            root_workflow_id=root_workflow_id,
            version_id=uuid.UUID(child),
            level=level + 1,
            memo=memo,
        )
        if code is not None:
            return code
    return None


_MESSAGES = {
    "body_not_found": "The Body Workflow does not exist in this Workspace",
    "body_archived": "The Body Workflow is archived",
    "body_not_published": "The Body Workflow has no published Version",
    "body_cycle": "The Body Workflow refers back to this Workflow",
    "body_too_deep": f"Body Workflows may nest at most {MAX_BODY_DEPTH} levels deep",
}


async def pin_bodies(
    conn: AsyncConnection,
    *,
    root_workflow_id: uuid.UUID,
    graph: Graph,
    catalog: NodeCatalog,
) -> dict[str, str]:
    """Pin every Body Workflow reference of `graph` to its active version. Returns node_key ->
    version id as text (empty when the graph has no references). Raises ProblemError 422
    `graph_invalid` with one error per bad reference, pointing at its Node."""
    pinned: dict[str, str] = {}
    errors: list[dict[str, str]] = []
    memo: dict[uuid.UUID, tuple[uuid.UUID, dict[str, str]]] = {}
    for ref in _references(graph, catalog):
        if ref.workflow_id == root_workflow_id:
            errors.append(
                _error(
                    ref.node_index,
                    ref.pointer,
                    ref.node_key,
                    "body_cycle",
                    _MESSAGES["body_cycle"],
                )
            )
            continue
        row = (
            await conn.execute(
                select(workflows.c.archived_at, workflows.c.active_version_id).where(
                    workflows.c.id == ref.workflow_id
                )
            )
        ).one_or_none()
        if row is None:
            code = "body_not_found"
        elif row.archived_at is not None:
            code = "body_archived"
        elif row.active_version_id is None:
            code = "body_not_published"
        else:
            code = (
                await _chain_code(
                    conn,
                    root_workflow_id=root_workflow_id,
                    version_id=row.active_version_id,
                    level=1,
                    memo=memo,
                )
                or ""
            )
            if not code:
                pinned[ref.node_key] = str(row.active_version_id)
                continue
        errors.append(_error(ref.node_index, ref.pointer, ref.node_key, code, _MESSAGES[code]))
    if errors:
        raise ProblemError(422, "graph_invalid", "The workflow draft is invalid", errors=errors)
    return pinned
