"""The input document every JSONata expression in a Run is evaluated against (spec: "Expressions
and Templates").

    {"trigger": <trigger payload>, "steps": {<key>: {"output": <output or null>}}}

Every Node key gets an entry, so a reference to a Step that never ran reads null instead of
undefined. Undefined is reserved for references that name nothing at all.
"""

from collections.abc import Iterable, Mapping
from typing import Any


def build_expression_data(
    trigger: Any,
    step_outputs: Mapping[str, Any],
    all_node_keys: Iterable[str],
    resume_urls: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """`resume_urls` maps the key of each Wait Step that is waiting to its resume URL (ticket 49).
    Only those Steps get a `resume_url` entry, so a Step that is not waiting has none."""
    urls = resume_urls or {}
    steps: dict[str, dict[str, Any]] = {}
    for key in all_node_keys:
        entry: dict[str, Any] = {"output": step_outputs.get(key)}
        if key in urls:
            entry["resume_url"] = urls[key]
        steps[key] = entry
    return {"trigger": trigger, "steps": steps}
