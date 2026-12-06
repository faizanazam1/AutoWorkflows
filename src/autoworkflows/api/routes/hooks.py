"""Webhook intake: POST or PUT /hooks/{token} (mounted at /hooks, outside /api, so CSRF does not
apply). The token is the only credential. The logic is in autoworkflows.triggers.webhook.

POST /hooks/resume/{token} continues a waiting Wait Step (ticket 49): 202 with the Run's id; 404
unknown token; 409 already_resumed (the token was used) or not_waiting; 413 over 1 MiB.

Answers: 202 with the new Run's id; 200 with the existing Run's id for a repeated key; 401 a
missing, wrong or stale HMAC signature (invalid_signature, stale_timestamp); 404 unknown token;
410 workflow not live; 409 a reused key with a different body; 413 body over 1 MiB; 415
unsupported content type; 400 bad body.
"""

from typing import Any

from fastapi import APIRouter, Request, Response

from autoworkflows.api.deps import EngineDep
from autoworkflows.api.problems import ProblemError
from autoworkflows.nodes.registry import RegistryCatalog
from autoworkflows.triggers.resume import accept_resume
from autoworkflows.triggers.webhook import WebhookError, accept_webhook

router = APIRouter(tags=["webhooks"])


@router.post("/{token}")
@router.put("/{token}")
async def receive_webhook(
    token: str,
    request: Request,
    response: Response,
    engine: EngineDep,
) -> dict[str, Any]:
    catalog = RegistryCatalog(request.app.state.node_registry)
    quotas = request.app.state.settings.quotas()
    try:
        result = await accept_webhook(
            engine,
            catalog,
            quotas,
            keyring=request.app.state.keyring,
            space=request.app.state.space,
            token=token,
            method=request.method,
            headers=request.headers,
            query_pairs=list(request.query_params.multi_items()),
            stream=request.stream(),
        )
    except WebhookError as exc:
        raise ProblemError(
            exc.status,
            exc.code,
            exc.title,
            exc.detail,
            headers=exc.headers,
            **exc.extra,
        ) from exc
    response.status_code = 202 if result.created else 200
    return {"run_id": result.run_id}


@router.post("/resume/{token}")
async def receive_resume(
    token: str,
    request: Request,
    response: Response,
    engine: EngineDep,
) -> dict[str, Any]:
    try:
        result = await accept_resume(
            engine,
            token=token,
            content_type=request.headers.get("content-type"),
            content_length=request.headers.get("content-length"),
            stream=request.stream(),
        )
    except WebhookError as exc:
        raise ProblemError(
            exc.status,
            exc.code,
            exc.title,
            exc.detail,
            headers=exc.headers,
            **exc.extra,
        ) from exc
    response.status_code = 202
    return {"run_id": result.run_id}
