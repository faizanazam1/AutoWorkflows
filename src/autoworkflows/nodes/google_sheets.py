"""Google Sheets Node (ticket 07, spec "Node types" and "Outbound integrations").

Two operations on one spreadsheet, through the Sheets API v4 with a google_service_account
Credential (domain/google_jwt.py). The service account sees only the sheets shared with its email
address, so a 403 names that address: the fix is to share the sheet with it.

- append_rows: appends `values` (an array of arrays) after the last row of `range`. Output:
  {updated_range, updated_rows}.
- read_range: reads `range`. Output: {range, rows}. With `header_row`, each row is an object keyed
  by the first row, and cells the Sheets API left out (trailing blanks) read as "".

The bearer token comes from bind_credential (nodes/http.py), the same path the HTTP Node and the
polling Trigger use. Every call is paced at 60 a minute per Credential (the Sheets per-user
quota).

An append is recorded under the Lineage key (ctx.side_effect), as the Discord Node does: a Step
whose record is done returns the recorded result and appends nothing, so a retry or a Replay on
the same Lineage does not append twice. The record is pending before the request and done after
a success. Sheets has no idempotency key, so a crash, or a transport error, between the append
and the done write leaves the record pending, and the next Attempt appends again. Append-only
sheets are the case this Node is for: a row number is only stable when nothing deletes rows.

A 429 is retryable and waits for the Retry-After header. A 503 and other 5xx are retryable. A
403 is fatal and names the service account to share with, a 404 is fatal, and a 400 is fatal
with Google's own message. Other statuses are classified by domain/retries.py.
"""

import json
import re
import uuid
from typing import Any, ClassVar, Literal
from urllib.parse import quote

from pydantic import BaseModel, Field

from autoworkflows.domain.credentials import GOOGLE_SERVICE_ACCOUNT_KIND
from autoworkflows.domain.google_jwt import ServiceAccountKeyError, parse_service_account_key
from autoworkflows.domain.retries import (
    http_status_retryable,
    parse_retry_after,
    transport_error_retryable,
)
from autoworkflows.nodes.http import bind_credential
from autoworkflows.nodes.sdk import (
    Complete,
    CredentialUnreadable,
    Fail,
    HttpResponse,
    MissingCredential,
    NodeResult,
    NodeType,
    OutboundBlocked,
    OutboundTransportError,
    StepContext,
    credential_field,
    template_field,
)

KIND = "google_sheets"
# The Sheets API v4 spreadsheets collection. Tests point it at the scripted server.
SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
TIMEOUT_S = 30.0
# A spreadsheet id is a run of URL-safe characters. Checked before it goes into a path.
_SPREADSHEET_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
_MAX_MESSAGE_CHARS = 300


class GoogleSheetsConfig(BaseModel):
    operation: Literal["append_rows", "read_range"]
    credential_id: uuid.UUID = credential_field((GOOGLE_SERVICE_ACCOUNT_KIND,), default=...)
    spreadsheet_id: str = template_field(min_length=1, max_length=200)
    # A1 notation, for example Sheet1!A:D.
    range: str = template_field(min_length=1, max_length=300)
    # append_rows: a template that evaluates to an array of arrays, for example
    # {{ trigger.rows }} or a literal [["{{ trigger.name }}", "{{ trigger.email }}"]].
    values: Any = template_field(default=None)
    value_input_option: Literal["RAW", "USER_ENTERED"] = "USER_ENTERED"
    # read_range: return each row as an object keyed by the first row.
    header_row: bool = Field(default=False)


class GoogleSheetsNode(NodeType):
    type: ClassVar[str] = "google_sheets"
    version: ClassVar[int] = 1
    Config = GoogleSheetsConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    literal_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)
    credential_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)

    # The Sheets API's default per-user quota is 60 requests a minute. One bucket per Credential,
    # within the Workspace.
    rate_limit: ClassVar[tuple[int, float] | None] = (60, 60.0)

    @classmethod
    def rate_limit_key(cls, config: BaseModel) -> str | None:
        assert isinstance(config, GoogleSheetsConfig)
        return f"{KIND}:{config.credential_id}"

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, GoogleSheetsConfig)
        try:
            credential = await ctx.credentials.get(config.credential_id)
        except MissingCredential:
            return Fail("missing_credential", "the credential does not exist in this workspace")
        except CredentialUnreadable:
            return Fail("credential_unreadable", "the credential could not be decrypted")
        if credential.kind != GOOGLE_SERVICE_ACCOUNT_KIND:
            return Fail(
                "credential_kind_mismatch",
                f"a {credential.kind} credential cannot be used by a Google Sheets Node",
                retryable=False,
            )
        try:
            client_email = parse_service_account_key(credential.secret["key_json"]).client_email
        except ServiceAccountKeyError:
            return Fail("credential_unreadable", "the credential has an unexpected shape")

        if not _SPREADSHEET_ID.fullmatch(config.spreadsheet_id):
            return Fail(
                "invalid_spreadsheet_id",
                "the spreadsheet id is not a Google spreadsheet id",
                retryable=False,
            )
        rows: list[list[Any]] | None = None
        if config.operation == "append_rows":
            rows = _rows(config.values)
            if rows is None:
                return Fail(
                    "invalid_values",
                    "append_rows needs values: an array of arrays, with at least one row",
                    retryable=False,
                )

        if rows is not None:
            record = await ctx.side_effect.begin(ctx.idempotency_key, KIND)
            if record.done:
                return Complete(output=record.result)

        url = _url(config, append=rows is not None)
        bound = await bind_credential(ctx.credentials, config.credential_id, url, {})
        if isinstance(bound, Fail):
            return bound
        url, headers = bound
        headers["Accept"] = "application/json"

        body: bytes | None = None
        method = "GET"
        if rows is not None:
            method = "POST"
            headers["Content-Type"] = "application/json"
            body = json.dumps({"values": rows}, allow_nan=False).encode("utf-8")
        try:
            response = await ctx.http.request(
                method, url, headers=headers, content=body, timeout_s=TIMEOUT_S
            )
        except OutboundBlocked as exc:
            return Fail(exc.code, exc.message, retryable=False)
        except OutboundTransportError as exc:
            return Fail(exc.kind, exc.message, retryable=transport_error_retryable(exc.kind))

        if rows is not None:
            return await _finish_append(ctx, response, client_email)
        return _finish_read(response, config.header_row, client_email)


def _url(config: GoogleSheetsConfig, *, append: bool) -> str:
    base = f"{SHEETS_API_BASE}/{config.spreadsheet_id}/values/{quote(config.range, safe='')}"
    if not append:
        return base
    return (
        f"{base}:append?valueInputOption={config.value_input_option}&insertDataOption=INSERT_ROWS"
    )


def _rows(values: Any) -> list[list[Any]] | None:
    """The rows to append, or None when `values` is not a non-empty array of arrays."""
    if not isinstance(values, list) or not values:
        return None
    rows: list[list[Any]] = []
    for row in values:
        if not isinstance(row, list):
            return None
        rows.append(row)
    return rows


async def _finish_append(ctx: StepContext, response: HttpResponse, client_email: str) -> NodeResult:
    """A success records the append as done, with what Sheets reports it wrote."""
    failure = _failure(response, client_email)
    if failure is not None:
        return failure
    updates = _object(response.body).get("updates")
    updates = updates if isinstance(updates, dict) else {}
    updated_range = updates.get("updatedRange")
    updated_rows = updates.get("updatedRows")
    result = {
        "updated_range": updated_range if isinstance(updated_range, str) else None,
        "updated_rows": updated_rows if isinstance(updated_rows, int) else None,
    }
    await ctx.side_effect.finish(ctx.idempotency_key, result)
    return Complete(output=result)


def _finish_read(response: HttpResponse, header_row: bool, client_email: str) -> NodeResult:
    failure = _failure(response, client_email)
    if failure is not None:
        return failure
    parsed = _object(response.body)
    range_name = parsed.get("range") if isinstance(parsed.get("range"), str) else None
    raw = parsed.get("values")
    grid: list[list[Any]] = []
    if isinstance(raw, list):
        grid = [row for row in raw if isinstance(row, list)]
    rows: list[Any] = _objects(grid) if header_row else grid
    return Complete(output={"range": range_name, "rows": rows})


def _objects(grid: list[list[Any]]) -> list[dict[str, Any]]:
    """Each row after the first as an object keyed by the first row. Missing trailing cells are
    blank, as Sheets does not send them."""
    if not grid:
        return []
    header = [str(cell) for cell in grid[0]]
    objects: list[dict[str, Any]] = []
    for row in grid[1:]:
        padded = row + [""] * (len(header) - len(row))
        objects.append(dict(zip(header, padded, strict=False)))
    return objects


def _failure(response: HttpResponse, client_email: str) -> Fail | None:
    """The Fail for a refused request, or None for a success (2xx)."""
    status = response.status
    if 200 <= status < 300:
        return None
    if status == 429:
        return Fail(
            "google_sheets_rate_limited",
            "Google rate limited the Sheets request",
            retryable=True,
            retry_after_s=parse_retry_after(response.headers.get("retry-after")),
        )
    if status == 403:
        return Fail(
            "google_sheet_forbidden",
            f"Share the sheet with {client_email}",
            retryable=False,
        )
    if status == 404:
        return Fail(
            "google_sheet_not_found",
            "the spreadsheet does not exist, or the Node names a range that is not in it",
            retryable=False,
        )
    if status == 400:
        return Fail(
            "google_sheets_bad_request",
            _google_message(response.body) or "Google rejected the request",
            retryable=False,
        )
    return Fail(
        f"google_sheets_http_{status}",
        f"Google Sheets answered HTTP {status}",
        retryable=http_status_retryable(status),
    )


def _object(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _google_message(raw: bytes) -> str | None:
    """Google's error.message, truncated. It describes the request, never a secret."""
    error = _object(raw).get("error")
    message = error.get("message") if isinstance(error, dict) else None
    return message[:_MAX_MESSAGE_CHARS] if isinstance(message, str) and message else None
