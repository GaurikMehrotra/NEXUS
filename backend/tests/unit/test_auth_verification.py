"""Token verification (ADR-006, threat T-01): every rejection case is exercised
with real signatures; the JWKS endpoint is served in-process through httpx."""

from __future__ import annotations

import base64
import json
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from app.auth.verification import (
    AuthError,
    AuthFailure,
    DevSigner,
    Hs256Verifier,
    JwksVerifier,
    build_verifier,
)
from tests.conftest import make_settings

ISSUER = "https://project.supabase.co/auth/v1"
AUDIENCE = "authenticated"
JWKS_URL = "https://project.supabase.co/auth/v1/.well-known/jwks.json"
SUB = "4f8b6a2e-1c3d-4e5f-8a9b-0c1d2e3f4a5b"

EC_KEY = ec.generate_private_key(ec.SECP256R1())
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ED_KEY = ed25519.Ed25519PrivateKey.generate()
OTHER_EC_KEY = ec.generate_private_key(ec.SECP256R1())


def jwk(private: Any, kid: str, alg: str) -> dict[str, Any]:
    algorithm = jwt.get_algorithm_by_name(alg)
    data: dict[str, Any] = json.loads(algorithm.to_jwk(private.public_key()))
    return {**data, "kid": kid, "alg": alg, "use": "sig"}


JWKS = {
    "keys": [
        jwk(EC_KEY, "ec-1", "ES256"),
        jwk(RSA_KEY, "rsa-1", "RS256"),
        jwk(ED_KEY, "ed-1", "EdDSA"),
        {
            "kty": "oct",
            "kid": "sym",
            "k": base64.urlsafe_b64encode(b"s" * 32).decode(),
            "alg": "HS256",
        },
    ]
}


def claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": SUB,
        "email": "Ada@Example.com",
        "iat": now,
        "exp": now + 600,
        "role": "service_role",  # ignored: roles come from PostgreSQL
        "session_id": "sess-1",
        "user_metadata": {"email_verified": True, "full_name": "Ada Lovelace"},
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def sign(payload: dict[str, Any], key: Any = EC_KEY, alg: str = "ES256", kid: str = "ec-1") -> str:
    return jwt.encode(payload, key, algorithm=alg, headers={"kid": kid})


class JwksServer:
    def __init__(self, document: dict[str, Any] | None = None, status: int = 200) -> None:
        self.document = document if document is not None else JWKS
        self.status = status
        self.requests = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        assert str(request.url) == JWKS_URL
        return httpx.Response(self.status, json=self.document)


def verifier(server: JwksServer, **kwargs: Any) -> JwksVerifier:
    client = httpx.AsyncClient(transport=httpx.MockTransport(server.handler))
    return JwksVerifier(
        jwks_url=JWKS_URL,
        issuer=ISSUER,
        audience=AUDIENCE,
        leeway=30,
        cache_seconds=600,
        client=client,
        **kwargs,
    )


async def rejected(v: Any, token: str) -> AuthFailure:
    with pytest.raises(AuthError) as info:
        await v.verify(token)
    return info.value.reason


# --- accepted tokens ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "alg", "kid"),
    [(EC_KEY, "ES256", "ec-1"), (RSA_KEY, "RS256", "rsa-1"), (ED_KEY, "EdDSA", "ed-1")],
)
async def test_valid_token_yields_only_subject_and_email(key: Any, alg: str, kid: str) -> None:
    identity = await verifier(JwksServer()).verify(sign(claims(), key, alg, kid))
    assert identity.user_id == uuid.UUID(SUB)
    assert identity.email == "ada@example.com"  # normalized
    assert identity.email_verified is True
    assert identity.display_name == "Ada Lovelace"
    assert len(identity.session_hash) == 32
    assert not hasattr(identity, "role")


async def test_top_level_email_verified_claim_is_honoured() -> None:
    token = sign(claims(user_metadata={}, email_verified=True))
    assert (await verifier(JwksServer()).verify(token)).email_verified is True


async def test_unverified_email_is_reported_not_rejected() -> None:
    token = sign(claims(user_metadata={"email_verified": False}))
    assert (await verifier(JwksServer()).verify(token)).email_verified is False


async def test_session_hash_differs_per_session() -> None:
    v = verifier(JwksServer())
    first = await v.verify(sign(claims(session_id="a")))
    second = await v.verify(sign(claims(session_id="b")))
    assert first.session_hash != second.session_hash


async def test_clock_skew_within_leeway_is_tolerated() -> None:
    now = int(time.time())
    token = sign(claims(exp=now - 10, iat=now - 600))
    assert (await verifier(JwksServer()).verify(token)).user_id == uuid.UUID(SUB)


# --- rejected tokens ---------------------------------------------------------------


async def test_expired() -> None:
    now = int(time.time())
    token = sign(claims(exp=now - 120, iat=now - 720))
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.EXPIRED


async def test_not_yet_valid() -> None:
    token = sign(claims(nbf=int(time.time()) + 300))
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.NOT_YET_VALID


async def test_issued_in_the_future() -> None:
    now = int(time.time())
    token = sign(claims(iat=now + 300, exp=now + 900))
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.NOT_YET_VALID


async def test_wrong_issuer() -> None:
    token = sign(claims(iss="https://evil.example.com/auth/v1"))
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.WRONG_ISSUER


async def test_wrong_audience() -> None:
    token = sign(claims(aud="anon"))
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.WRONG_AUDIENCE


async def test_bad_signature_from_another_key_with_a_known_kid() -> None:
    token = sign(claims(), OTHER_EC_KEY, "ES256", "ec-1")
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.BAD_SIGNATURE


async def test_tampered_payload() -> None:
    header, _, signature = sign(claims()).split(".")
    forged = base64.urlsafe_b64encode(json.dumps(claims(sub=str(uuid.uuid4()))).encode())
    token = f"{header}.{forged.decode().rstrip('=')}.{signature}"
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.BAD_SIGNATURE


async def test_alg_none() -> None:
    token = jwt.encode(claims(), key="", algorithm="none", headers={"kid": "ec-1"})
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.UNSUPPORTED_ALGORITHM


def _hs256_with(secret: bytes, kid: str) -> str:
    """Hand-built HS256 token: PyJWT refuses to use a PEM public key as an HMAC secret."""

    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).decode().rstrip("=")

    import hashlib
    import hmac

    signing_input = (
        f"{b64(json.dumps({'alg': 'HS256', 'typ': 'JWT', 'kid': kid}).encode())}."
        f"{b64(json.dumps(claims()).encode())}"
    )
    signature = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{b64(signature)}"


async def test_algorithm_confusion_hs256_signed_with_the_public_key() -> None:
    public_pem = RSA_KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    token = _hs256_with(public_pem, "rsa-1")
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.UNSUPPORTED_ALGORITHM


async def test_algorithm_confusion_header_alg_differs_from_the_key() -> None:
    # A valid RS256 signature presented under the EC key's ID.
    token = sign(claims(), RSA_KEY, "RS256", "ec-1")
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.UNSUPPORTED_ALGORITHM


async def test_symmetric_keys_in_the_jwks_are_never_used() -> None:
    token = jwt.encode(claims(), b"s" * 32, algorithm="HS256", headers={"kid": "sym"})
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.UNSUPPORTED_ALGORITHM


async def test_unknown_kid() -> None:
    token = sign(claims(), EC_KEY, "ES256", "rotated-away")
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.UNKNOWN_KEY


async def test_missing_kid() -> None:
    token = jwt.encode(claims(), EC_KEY, algorithm="ES256")
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.UNKNOWN_KEY


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(lambda: claims(sub="not-a-uuid"), id="non-uuid-sub"),
        pytest.param(lambda: claims(email=None), id="no-email"),
        pytest.param(lambda: claims(email="no-at-sign"), id="bad-email"),
        pytest.param(lambda: claims(is_anonymous=True), id="anonymous"),
    ],
)
async def test_invalid_identity_claims(payload: Callable[[], dict[str, Any]]) -> None:
    token = sign(payload())
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.INVALID_CLAIMS


@pytest.mark.parametrize("claim", ["exp", "iat", "sub", "iss", "aud"])
async def test_required_claims(claim: str) -> None:
    payload = claims()
    del payload[claim]
    reason = await rejected(verifier(JwksServer()), sign(payload))
    assert reason is AuthFailure.INVALID_CLAIMS


@pytest.mark.parametrize("token", ["", "abc", "a.b", "a.b.c.d", "x" * 9000])
async def test_malformed(token: str) -> None:
    assert await rejected(verifier(JwksServer()), token) is AuthFailure.MALFORMED


# --- key handling ------------------------------------------------------------------


async def test_keys_are_cached() -> None:
    server = JwksServer()
    v = verifier(server)
    for _ in range(5):
        await v.verify(sign(claims()))
    assert server.requests == 1


async def test_unknown_kid_refreshes_at_most_once_per_interval() -> None:
    server = JwksServer()
    v = verifier(server)
    await v.verify(sign(claims()))
    for _ in range(10):
        await rejected(v, sign(claims(), EC_KEY, "ES256", "forged"))
    assert server.requests == 1  # the cache is fresh; no refresh within min_refresh_seconds


async def test_rotated_key_is_picked_up_on_refresh() -> None:
    server = JwksServer({"keys": [jwk(EC_KEY, "ec-1", "ES256")]})
    v = verifier(server, min_refresh_seconds=0)
    await v.verify(sign(claims()))
    server.document = {"keys": [jwk(EC_KEY, "ec-1", "ES256"), jwk(RSA_KEY, "rsa-2", "RS256")]}
    identity = await v.verify(sign(claims(), RSA_KEY, "RS256", "rsa-2"))
    assert identity.user_id == uuid.UUID(SUB)
    assert server.requests == 2


async def test_provider_outage_without_cached_keys() -> None:
    v = verifier(JwksServer(status=503))
    assert await rejected(v, sign(claims())) is AuthFailure.KEYS_UNAVAILABLE


async def test_provider_outage_keeps_cached_keys() -> None:
    server = JwksServer()
    v = verifier(server, min_refresh_seconds=0)
    v._cache_seconds = 0  # every call tries to refresh
    await v.verify(sign(claims()))
    server.status = 503
    assert (await v.verify(sign(claims()))).user_id == uuid.UUID(SUB)


# --- HS256 and the development signer ------------------------------------------------

SECRET = "an-hs256-secret-that-is-long-enough-123"


async def test_hs256_valid_and_rejections() -> None:
    v = Hs256Verifier(secret=SECRET, issuer=ISSUER, audience=AUDIENCE, leeway=30)
    token = jwt.encode(claims(), SECRET, algorithm="HS256")
    assert (await v.verify(token)).email == "ada@example.com"
    wrong = jwt.encode(claims(), SECRET + "x", algorithm="HS256")
    assert await rejected(v, wrong) is AuthFailure.BAD_SIGNATURE
    assert await rejected(v, sign(claims())) is AuthFailure.UNSUPPORTED_ALGORITHM
    none = jwt.encode(claims(), key="", algorithm="none")
    assert await rejected(v, none) is AuthFailure.UNSUPPORTED_ALGORITHM


async def test_dev_signer_round_trip_and_stable_subject() -> None:
    signer = DevSigner(audience=AUDIENCE, leeway=30)
    identity = await signer.verify(signer.issue("Grace@Example.com", display_name="Grace"))
    assert identity.user_id == DevSigner.subject_for("grace@example.com")
    assert identity.email_verified is True
    assert identity.display_name == "Grace"


async def test_dev_tokens_from_another_process_are_rejected() -> None:
    issued = DevSigner(audience=AUDIENCE, leeway=30).issue("grace@example.com")
    other = DevSigner(audience=AUDIENCE, leeway=30)
    assert await rejected(other, issued) is AuthFailure.BAD_SIGNATURE


async def test_dev_signer_rejects_expired_and_foreign_tokens() -> None:
    signer = DevSigner(audience=AUDIENCE, leeway=0)
    expired = signer.issue("a@example.com", ttl_seconds=-10)
    assert await rejected(signer, expired) is AuthFailure.EXPIRED
    assert await rejected(signer, sign(claims())) is AuthFailure.UNKNOWN_KEY


def test_build_verifier_follows_the_configured_mode() -> None:
    assert isinstance(build_verifier(make_settings(auth_mode="dev")), DevSigner)
    hs = make_settings(auth_mode="hs256", auth_issuer=ISSUER, auth_hs256_secret=SECRET)
    assert isinstance(build_verifier(hs), Hs256Verifier)
    jwks = make_settings(auth_mode="jwks", auth_issuer=ISSUER, auth_jwks_url=JWKS_URL)
    assert isinstance(build_verifier(jwks), JwksVerifier)
