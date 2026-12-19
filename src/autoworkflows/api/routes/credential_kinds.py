"""The Credential kinds and the fields of each (spec "Credentials and Settings").

Read from the domain's kind registry (`domain/credentials.py`), so a kind added there shows up
here with no change to this module. The Credentials page builds its form from this list.

A field's label, and whether it is a secret, come from the field's `json_schema_extra`
(`{"label": ..., "secret": True}`) when the domain sets them. `"multiline": True` asks for a
multi-line input. Otherwise the label is the field
name in words, and a field named like a secret value (token, value, password, url) is secret.
"""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from autoworkflows.api.context import RequestContextDep
from autoworkflows.domain import credentials as credential_domain

router = APIRouter(tags=["credentials"])

_SECRET_FIELD_NAMES = frozenset({"token", "value", "password", "secret", "url", "key"})


class CredentialKindField(BaseModel):
    name: str
    label: str
    secret: bool
    required: bool
    # The JSON type of the value: "string", "integer", "number" or "boolean".
    type: str
    # The allowed values, when the field is a choice. Empty otherwise.
    choices: list[str]
    # A secret that spans lines (a JSON key file): the form shows a multi-line input.
    multiline: bool = False


class CredentialKind(BaseModel):
    kind: str
    label: str
    fields: list[CredentialKindField]


_ACRONYMS = {
    "smtp": "SMTP",
    "imap": "IMAP",
    "http": "HTTP",
    "api": "API",
    "url": "URL",
    "openai": "OpenAI",
}


def _words(name: str) -> str:
    text = " ".join(_ACRONYMS.get(word, word) for word in name.replace("_", " ").split())
    return text[:1].upper() + text[1:]


def _field_type(schema: dict[str, Any]) -> str:
    declared = schema.get("type")
    if isinstance(declared, str):
        return declared
    for option in schema.get("anyOf", []):
        option_type = option.get("type")
        if isinstance(option_type, str) and option_type != "null":
            return option_type
    return "string"


def _kind_fields(model: Any) -> list[CredentialKindField]:
    schema: dict[str, Any] = model.model_json_schema()
    required = set(schema.get("required", []))
    fields: list[CredentialKindField] = []
    for name, prop in schema.get("properties", {}).items():
        label = prop.get("label") or _words(name)
        secret = prop.get("secret")
        fields.append(
            CredentialKindField(
                name=name,
                label=str(label),
                secret=bool(secret) if secret is not None else name in _SECRET_FIELD_NAMES,
                required=name in required,
                type=_field_type(prop),
                choices=[str(choice) for choice in prop.get("enum", [])],
                multiline=bool(prop.get("multiline", False)),
            )
        )
    return fields


@router.get("/credential-kinds", response_model=list[CredentialKind])
async def list_credential_kinds(_ctx: RequestContextDep) -> list[CredentialKind]:
    models = credential_domain._MODELS  # pyright: ignore[reportPrivateUsage]
    return [
        CredentialKind(kind=kind, label=_words(kind), fields=_kind_fields(model))
        for kind, model in models.items()
    ]
