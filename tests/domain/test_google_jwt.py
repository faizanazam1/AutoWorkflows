"""The service account key and its JWT assertion (ticket 07), and the Credential rules around it.

The key pair is generated here, never committed. The signature is checked with the public key, so
the test fails if the assertion is not what Google would accept.
"""

import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import autoworkflows.domain.credentials as credentials
from autoworkflows.domain.google_jwt import (
    ServiceAccountKeyError,
    build_assertion,
    parse_service_account_key,
)

TOKEN_URI = "https://oauth2.googleapis.com/token"


@pytest.fixture(scope="module")
def pair() -> tuple[str, rsa.RSAPublicKey]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    return pem, private.public_key()


def _key(pem: str, **overrides: object) -> str:
    key: dict[str, object] = {
        "type": "service_account",
        "private_key": pem,
        "client_email": "bot@demo.iam.gserviceaccount.com",
        "token_uri": TOKEN_URI,
    }
    key.update(overrides)
    return json.dumps(key, indent=2)


def _b64_decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def test_the_assertion_is_an_rs256_jwt_signed_by_the_key(
    pair: tuple[str, rsa.RSAPublicKey],
) -> None:
    pem, public = pair
    key = parse_service_account_key(_key(pem))

    token = build_assertion(key, scopes="scope-a scope-b", now=1_700_000_000)

    header_part, claims_part, signature_part = token.split(".")
    public.verify(
        _b64_decode(signature_part),
        f"{header_part}.{claims_part}".encode("ascii"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    assert json.loads(_b64_decode(header_part)) == {"alg": "RS256", "typ": "JWT"}
    assert json.loads(_b64_decode(claims_part)) == {
        "iss": "bot@demo.iam.gserviceaccount.com",
        "scope": "scope-a scope-b",
        "aud": TOKEN_URI,
        "iat": 1_700_000_000,
        "exp": 1_700_003_600,
    }


def test_a_key_that_is_not_a_service_account_is_refused(pair: tuple[str, rsa.RSAPublicKey]) -> None:
    with pytest.raises(ServiceAccountKeyError) as caught:
        parse_service_account_key(_key(pair[0], type="authorized_user"))
    assert caught.value.code == "key_json_invalid"


def test_a_key_with_no_client_email_is_refused(pair: tuple[str, rsa.RSAPublicKey]) -> None:
    raw = json.loads(_key(pair[0]))
    del raw["client_email"]
    with pytest.raises(ServiceAccountKeyError, match="client_email"):
        parse_service_account_key(json.dumps(raw))


def test_text_that_is_not_json_is_refused() -> None:
    with pytest.raises(ServiceAccountKeyError, match="not valid JSON"):
        parse_service_account_key("{not json")


def test_the_private_key_must_be_rsa_pem(pair: tuple[str, rsa.RSAPublicKey]) -> None:
    with pytest.raises(ServiceAccountKeyError, match="PEM"):
        parse_service_account_key(
            _key("-----BEGIN PRIVATE KEY-----\nnot base64\n-----END PRIVATE KEY-----")
        )


def test_a_multi_line_key_file_is_accepted_as_a_secret(pair: tuple[str, rsa.RSAPublicKey]) -> None:
    secret = {"key_json": _key(pair[0]), "scopes": "https://www.googleapis.com/auth/spreadsheets"}

    parsed = credentials.parse_secret("google_service_account", secret)

    assert parsed["key_json"] == secret["key_json"]
    assert parsed["scopes"] == "https://www.googleapis.com/auth/spreadsheets"


def test_the_scopes_default_and_the_secret_values_cover_the_key_and_its_private_key(
    pair: tuple[str, rsa.RSAPublicKey],
) -> None:
    parsed = credentials.parse_secret("google_service_account", {"key_json": _key(pair[0])})

    assert parsed["scopes"] == credentials.GOOGLE_DEFAULT_SCOPES
    values = credentials.secret_values("google_service_account", parsed)
    assert parsed["key_json"] in values
    assert pair[0] in values


def test_a_token_uri_outside_the_allow_list_is_refused(pair: tuple[str, rsa.RSAPublicKey]) -> None:
    with pytest.raises(credentials.SecretError) as caught:
        credentials.parse_secret(
            "google_service_account",
            {"key_json": _key(pair[0], token_uri="https://example.com/token")},
        )
    assert caught.value.path == "/secret/key_json"


def test_a_line_break_is_allowed_only_in_the_multi_line_field() -> None:
    with pytest.raises(credentials.SecretError, match="control character"):
        credentials.parse_secret("header", {"header_name": "X-Key", "value": "abc\ndef"})
    with pytest.raises(credentials.SecretError, match="control character"):
        credentials.parse_secret(
            "google_service_account",
            {"key_json": '{"a": 1}\x00', "scopes": "https://www.googleapis.com/auth/spreadsheets"},
        )
