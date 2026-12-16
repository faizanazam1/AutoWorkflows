"""Workflow export, import and duplicate."""

import json
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from tests.harness.database import TestDatabase
from tests.harness.workflows import edge, graph, node

API = "/api/v1"
WORKFLOWS = f"{API}/workflows"
SECRET = "sk-live-NEVER-IN-AN-EXPORT-1a2b3c"


async def _create(client: AsyncClient, name: str, draft: dict[str, Any] | None = None) -> str:
    body: dict[str, Any] = {"name": name}
    if draft is not None:
        body["draft"] = draft
    response = await client.post(WORKFLOWS, json=body)
    assert response.status_code == 201, response.text
    workflow_id: str = response.json()["id"]
    return workflow_id


async def _credential(client: AsyncClient, name: str = "stripe") -> str:
    response = await client.post(
        f"{API}/credentials", json={"name": name, "kind": "bearer", "secret": {"token": SECRET}}
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


def _http_draft(credential_id: str) -> dict[str, Any]:
    return graph(
        [
            node("a"),
            node("call", "http", url="https://api.example.test/x", credential_id=credential_id),
        ],
        [edge("e1", "a", "call")],
    )


async def _export(client: AsyncClient, workflow_id: str) -> dict[str, Any]:
    response = await client.get(f"{WORKFLOWS}/{workflow_id}/export")
    assert response.status_code == 200, response.text
    document: dict[str, Any] = response.json()
    return document


# ---- export ----------------------------------------------------------------------------------


async def test_export_is_a_versioned_document_with_the_draft_only(
    app_client: AsyncClient,
) -> None:
    draft = graph([node("a"), node("b")], [edge("e1", "a", "b")])
    workflow_id = await _create(app_client, "Exported", draft)
    await app_client.patch(
        f"{WORKFLOWS}/{workflow_id}", json={"max_concurrent_runs": 2, "output_expression": "1"}
    )

    document = await _export(app_client, workflow_id)

    assert document["format"] == "autoworkflows.workflow"
    assert document["format_version"] == 1
    assert document["name"] == "Exported"
    assert document["draft"] == draft
    assert document["output_expression"] == "1"
    assert document["settings"]["max_concurrent_runs"] == 2
    assert set(document) == {
        "format",
        "format_version",
        "name",
        "draft",
        "output_expression",
        "settings",
    }


async def test_export_has_no_credentials_trigger_tokens_or_database_ids(
    app_client: AsyncClient, db: TestDatabase
) -> None:
    credential_id = await _credential(app_client)
    workflow_id = await _create(app_client, "Calls out", _http_draft(credential_id))
    trigger = (
        await app_client.post(
            f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
        )
    ).json()
    token = trigger["url"].rsplit("/", 1)[1]

    response = await app_client.get(f"{WORKFLOWS}/{workflow_id}/export")

    assert response.status_code == 200
    text_body = response.text
    assert SECRET not in text_body
    assert token not in text_body
    assert credential_id not in text_body
    assert workflow_id not in text_body
    assert trigger["id"] not in text_body
    call = next(n for n in response.json()["draft"]["nodes"] if n["key"] == "call")
    assert call["config"]["credential_id"] == {"$credential": {"name": "stripe", "kind": "bearer"}}
    async with db.owner_engine.connect() as conn:
        # Export writes nothing.
        count = (
            await conn.execute(text("SELECT count(*) FROM audit_log WHERE action LIKE '%export%'"))
        ).scalar_one()
    assert count == 0


async def test_export_of_an_unknown_workflow_is_404(app_client: AsyncClient) -> None:
    response = await app_client.get(f"{WORKFLOWS}/0192b6f0-0000-7000-8000-000000000000/export")

    assert response.status_code == 404


# ---- import ----------------------------------------------------------------------------------


async def test_import_creates_a_new_workflow_from_an_export(app_client: AsyncClient) -> None:
    draft = graph([node("a"), node("b")], [edge("e1", "a", "b")])
    source = await _create(app_client, "Original", draft)
    document = await _export(app_client, source)

    response = await app_client.post(f"{WORKFLOWS}/import", json=document)

    assert response.status_code == 201, response.text
    imported = response.json()
    assert imported["id"] != source
    assert imported["name"] == "Original"
    assert imported["draft"] == draft
    assert imported["draft_issues"] == []
    assert imported["active_version_id"] is None
    assert imported["enabled"] is False
    names = [item["name"] for item in (await app_client.get(WORKFLOWS)).json()["items"]]
    assert sorted(names) == ["Original", "Original"]


async def test_import_keeps_workflow_settings_and_the_output_expression(
    app_client: AsyncClient,
) -> None:
    source = await _create(app_client, "Tuned", graph([node("a")]))
    await app_client.patch(
        f"{WORKFLOWS}/{source}",
        json={"max_concurrent_runs": 3, "on_limit": "drop", "output_expression": "steps.a.output"},
    )

    imported = (
        await app_client.post(f"{WORKFLOWS}/import", json=await _export(app_client, source))
    ).json()

    assert imported["max_concurrent_runs"] == 3
    assert imported["on_limit"] == "drop"
    assert imported["output_expression"] == "steps.a.output"


async def test_import_reconnects_a_credential_by_name(app_client: AsyncClient) -> None:
    credential_id = await _credential(app_client)
    source = await _create(app_client, "Calls out", _http_draft(credential_id))
    document = await _export(app_client, source)

    imported = (await app_client.post(f"{WORKFLOWS}/import", json=document)).json()

    call = next(n for n in imported["draft"]["nodes"] if n["key"] == "call")
    assert call["config"]["credential_id"] == credential_id


async def test_import_refuses_a_missing_credential_and_creates_nothing(
    app_client: AsyncClient,
) -> None:
    credential_id = await _credential(app_client)
    source = await _create(app_client, "Calls out", _http_draft(credential_id))
    document = await _export(app_client, source)
    await app_client.delete(f"{API}/credentials/{credential_id}", params={"confirm": "true"})

    response = await app_client.post(f"{WORKFLOWS}/import", json=document)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "import_unresolved"
    (problem,) = body["errors"]
    assert problem["code"] == "credential_missing"
    assert problem["node_key"] == "call"
    assert "stripe" in problem["message"]
    assert len((await app_client.get(WORKFLOWS)).json()["items"]) == 1


async def test_import_refuses_a_credential_of_another_kind(app_client: AsyncClient) -> None:
    credential_id = await _credential(app_client)
    source = await _create(app_client, "Calls out", _http_draft(credential_id))
    document = await _export(app_client, source)
    await app_client.delete(f"{API}/credentials/{credential_id}", params={"confirm": "true"})
    await app_client.post(
        f"{API}/credentials",
        json={
            "name": "stripe",
            "kind": "header",
            "secret": {"header_name": "X-Key", "value": SECRET},
        },
    )

    response = await app_client.post(f"{WORKFLOWS}/import", json=document)

    assert response.status_code == 422
    assert [e["code"] for e in response.json()["errors"]] == ["credential_kind_mismatch"]


async def test_import_refuses_a_missing_body_workflow_and_reconnects_an_existing_one(
    app_client: AsyncClient,
) -> None:
    body_id = await _create(app_client, "Child flow", graph([node("a")]))
    parent = await _create(
        app_client,
        "Parent",
        graph([node("call", "subworkflow", workflow_id=body_id)]),
    )
    document = await _export(app_client, parent)
    assert document["draft"]["nodes"][0]["config"]["workflow_id"] == {
        "$workflow": {"name": "Child flow"}
    }

    ok = await app_client.post(f"{WORKFLOWS}/import", json=document)
    assert ok.status_code == 201, ok.text
    assert ok.json()["draft"]["nodes"][0]["config"]["workflow_id"] == body_id

    assert (await app_client.delete(f"{WORKFLOWS}/{body_id}")).status_code == 204
    refused = await app_client.post(f"{WORKFLOWS}/import", json=document)
    assert refused.status_code == 422
    assert refused.json()["code"] == "import_unresolved"
    assert [e["code"] for e in refused.json()["errors"]] == ["body_workflow_missing"]


async def test_import_refuses_an_unknown_format_version_with_a_clear_error(
    app_client: AsyncClient,
) -> None:
    source = await _create(app_client, "Original")
    document = await _export(app_client, source)
    document["format_version"] = 2

    response = await app_client.post(f"{WORKFLOWS}/import", json=document)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "unsupported_format_version"
    assert "2" in body["detail"]
    assert body["supported_versions"] == [1]
    assert len((await app_client.get(WORKFLOWS)).json()["items"]) == 1


async def test_import_refuses_files_that_are_not_workflow_exports(
    app_client: AsyncClient,
) -> None:
    for bad in (
        {},
        {"format": "something.else", "format_version": 1, "name": "x", "draft": {}},
        {"format": "autoworkflows.workflow", "format_version": "1", "name": "x", "draft": {}},
        {"format": "autoworkflows.workflow", "format_version": 1, "name": "", "draft": {}},
        {"format": "autoworkflows.workflow", "format_version": 1, "name": "x", "draft": []},
    ):
        response = await app_client.post(f"{WORKFLOWS}/import", json=bad)

        assert response.status_code == 422, (bad, response.text)
        assert response.json()["code"] == "import_invalid", bad
    not_json = await app_client.post(
        f"{WORKFLOWS}/import", content=b"not json", headers={"Content-Type": "application/json"}
    )
    assert not_json.status_code == 422
    assert (await app_client.get(WORKFLOWS)).json()["items"] == []


async def test_import_reports_draft_problems_without_refusing_the_save(
    app_client: AsyncClient,
) -> None:
    document = {
        "format": "autoworkflows.workflow",
        "format_version": 1,
        "name": "Broken but kept",
        "draft": graph([node("a"), node("b")], [edge("e1", "a", "missing")]),
    }

    response = await app_client.post(f"{WORKFLOWS}/import", json=document)

    assert response.status_code == 201, response.text
    assert response.json()["draft_issues"]


async def test_the_file_round_trips_through_json_text(app_client: AsyncClient) -> None:
    source = await _create(app_client, "Round trip", graph([node("a")]))
    text_form = json.dumps(await _export(app_client, source))

    response = await app_client.post(
        f"{WORKFLOWS}/import", content=text_form, headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 201, response.text


# ---- duplicate -------------------------------------------------------------------------------


async def test_duplicate_copies_the_draft_with_a_new_name_and_no_triggers(
    app_client: AsyncClient,
) -> None:
    draft = graph([node("a"), node("b")], [edge("e1", "a", "b")])
    source = await _create(app_client, "Original", draft)
    await app_client.post(f"{WORKFLOWS}/{source}/publish")
    await app_client.post(f"{WORKFLOWS}/{source}/enable")
    await app_client.post(f"{WORKFLOWS}/{source}/triggers", json={"kind": "webhook", "config": {}})

    response = await app_client.post(f"{WORKFLOWS}/{source}/duplicate")

    assert response.status_code == 201, response.text
    copy = response.json()
    assert copy["id"] != source
    assert copy["name"] == "Original (copy)"
    assert copy["draft"] == draft
    assert copy["enabled"] is False
    assert copy["active_version_id"] is None
    triggers = (await app_client.get(f"{WORKFLOWS}/{copy['id']}/triggers")).json()
    assert triggers == {"items": [], "next_cursor": None} or triggers == []
    # The original is untouched.
    original = (await app_client.get(f"{WORKFLOWS}/{source}")).json()
    assert original["enabled"] is True


async def test_duplicate_takes_an_explicit_name_and_404s_for_an_unknown_workflow(
    app_client: AsyncClient,
) -> None:
    source = await _create(app_client, "Original")

    named = await app_client.post(f"{WORKFLOWS}/{source}/duplicate", json={"name": "Variation"})
    missing = await app_client.post(f"{WORKFLOWS}/0192b6f0-0000-7000-8000-000000000000/duplicate")

    assert named.status_code == 201
    assert named.json()["name"] == "Variation"
    assert missing.status_code == 404


async def test_a_long_name_still_fits_when_duplicated(app_client: AsyncClient) -> None:
    source = await _create(app_client, "n" * 100)

    copy = (await app_client.post(f"{WORKFLOWS}/{source}/duplicate")).json()

    assert len(copy["name"]) <= 100
    assert copy["name"].endswith("(copy)")
