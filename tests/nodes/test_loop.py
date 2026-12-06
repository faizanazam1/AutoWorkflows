"""Loop Node config (ticket 52): the defaults and bounds the editor and publish rely on."""

import uuid

import pytest
from pydantic import ValidationError

from autoworkflows.nodes.loop import LoopConfig, LoopNode

BODY = str(uuid.UUID(int=1))


def _config(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {"items": "[1, 2]", "workflow_id": BODY}
    base.update(overrides)
    return base


def test_the_defaults_are_concurrency_five_collect_true_and_continue() -> None:
    config = LoopConfig.model_validate(_config())

    assert config.concurrency == 5
    assert config.collect is True
    assert config.mode == "continue"
    assert config.input is None


@pytest.mark.parametrize("concurrency", [0, 21])
def test_concurrency_outside_one_to_twenty_is_refused(concurrency: int) -> None:
    with pytest.raises(ValidationError):
        LoopConfig.model_validate(_config(concurrency=concurrency))


@pytest.mark.parametrize("concurrency", [1, 20])
def test_the_concurrency_bounds_themselves_are_allowed(concurrency: int) -> None:
    assert LoopConfig.model_validate(_config(concurrency=concurrency)).concurrency == concurrency


def test_an_unknown_failure_mode_is_refused() -> None:
    with pytest.raises(ValidationError):
        LoopConfig.model_validate(_config(mode="ignore"))


def test_the_node_is_registered_as_loop_with_its_items_and_workflow_declared() -> None:
    assert LoopNode.type == "loop"
    assert LoopNode.expression_fields == ("/items", "/input")
    assert LoopNode.body_workflow_fields == ("/workflow_id",)
