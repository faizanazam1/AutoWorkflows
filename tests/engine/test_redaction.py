"""The redactor and the log buffer's scrubbing (spec "Secrets", story 85). Pure where possible."""

import base64
import re
import uuid
from urllib.parse import quote, quote_plus

from httpx import AsyncClient

from autoworkflows.domain.credentials import secret_values
from autoworkflows.engine.logs import LogBuffer
from autoworkflows.engine.redaction import REDACTED, Redactor
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.workflows import graph, node, publish_workflow

SECRET = "Sup3r/Secret+Val=ue"


def _all_forms(secret: str) -> list[str]:
    raw = secret.encode()
    return [
        secret,
        base64.b64encode(raw).decode(),
        base64.b64encode(raw).decode().rstrip("="),
        base64.urlsafe_b64encode(raw).decode(),
        base64.urlsafe_b64encode(raw).decode().rstrip("="),
        quote(secret, safe=""),
        quote(secret),
        quote_plus(secret, safe=""),
        quote_plus(secret),
    ]


def test_every_raw_and_encoded_form_is_replaced() -> None:
    redactor = Redactor()
    redactor.register([SECRET])

    for form in _all_forms(SECRET):
        assert redactor.scrub_text(f"a {form} b") == f"a {REDACTED} b", form


def test_lowercase_percent_hex_is_also_replaced() -> None:
    redactor = Redactor()
    redactor.register([SECRET])
    lowered = re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), quote(SECRET, safe=""))

    assert redactor.scrub_text(lowered) == REDACTED


def test_the_longest_matching_form_wins() -> None:
    redactor = Redactor()
    redactor.register(["abcd", "abcdefgh"])

    assert redactor.scrub_text("abcdefgh") == REDACTED
    assert redactor.scrub_text("xabcdy") == f"x{REDACTED}y"


def test_values_shorter_than_four_characters_are_not_registered() -> None:
    redactor = Redactor()
    redactor.register(["abc"])

    assert not redactor.has_secrets
    assert redactor.scrub_text("abc") == "abc"


def test_dict_keys_and_nested_values_are_scrubbed_and_other_types_kept() -> None:
    redactor = Redactor()
    redactor.register([SECRET])

    scrubbed = redactor.scrub({SECRET: [SECRET, 1, True, None, {"k": quote(SECRET)}]})

    assert scrubbed == {REDACTED: [REDACTED, 1, True, None, {"k": REDACTED}]}


def test_basic_auth_registers_the_joined_pair_in_base64() -> None:
    redactor = Redactor()
    redactor.register(secret_values("basic", {"username": "alice", "password": SECRET}))
    joined = base64.b64encode(f"alice:{SECRET}".encode()).decode()

    assert redactor.scrub_text(joined) == REDACTED


def test_a_discord_webhook_token_is_registered_on_its_own() -> None:
    url = "https://discord.com/api/webhooks/123456/abcdefgh_-1"
    redactor = Redactor()
    redactor.register(secret_values("discord_webhook", {"url": url}))

    assert redactor.scrub_text("token abcdefgh_-1 here") == f"token {REDACTED} here"


def test_a_slack_webhook_token_is_registered_on_its_own() -> None:
    url = "https://hooks.slack.com/services/T0123ABC/B0456DEF/slacktokenXYZ"
    redactor = Redactor()
    redactor.register(secret_values("slack_webhook", {"url": url}))

    assert redactor.scrub_text("token slacktokenXYZ here") == f"token {REDACTED} here"
    assert redactor.scrub_text(url) == REDACTED


def test_without_secrets_the_text_is_unchanged() -> None:
    assert Redactor().scrub({"a": "b"}) == {"a": "b"}


async def test_a_log_line_is_scrubbed_when_written_even_if_the_secret_arrives_later(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, graph([node("a", output=1)]))
    started = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    run_id = uuid.UUID(started.json()["id"])
    steps = (await client.get(f"/api/v1/runs/{run_id}/steps")).json()["items"]

    redactor = Redactor()
    buffer = LogBuffer(
        run_id=run_id,
        workspace_id=ws.id,
        step_id=uuid.UUID(steps[0]["id"]),
        node_key="a",
        attempt=1,
        redactor=redactor,
    )
    buffer.add(f"the key is {SECRET} and {base64.b64encode(SECRET.encode()).decode()}")
    # The secret is fetched after the line was logged. Scrubbing happens at the write.
    redactor.register([SECRET])
    await buffer.flush(db.engine_engine)

    events = (await client.get(f"/api/v1/runs/{run_id}/events", params={"limit": "500"})).text
    assert SECRET not in events
    assert base64.b64encode(SECRET.encode()).decode() not in events
    assert f"the key is {REDACTED} and {REDACTED}" in events
