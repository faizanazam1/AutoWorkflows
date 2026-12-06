"""The input document every JSONata expression in a Run is evaluated against (spec: "Expressions
and Templates").

    {"trigger": <trigger payload>, "steps": {<key>: {"output": <output or null>}}}

Every Node key gets an entry, so a reference to a Step that never ran reads null instead of
undefined. Undefined is reserved for references that name nothing at all.
"""

from collections.abc import Iterable, Mapping
from typing import Any


def build_expression_data(
    trigger: Any, step_outputs: Mapping[str, Any], all_node_keys: Iterable[str]
) -> dict[str, Any]:
    return {
        "trigger": trigger,
        "steps": {key: {"output": step_outputs.get(key)} for key in all_node_keys},
    }
