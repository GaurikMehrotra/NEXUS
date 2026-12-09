"""Access-token verification (ADR-006).

Three verifiers share one claim policy:

* ``JwksVerifier``: asymmetric tokens (RS256, ES256, EdDSA) checked against the
  provider's published JSON Web Key Set, e.g. Supabase Auth's
  ``/auth/v1/.well-known/jwks.json``.
* ``Hs256Verifier``: legacy shared-secret tokens; the secret stays on the server.
* ``DevSigner``: a key pair generated in memory at startup that both issues and
  verifies tokens. Registered only in development and test (settings refuse
  ``auth_mode=dev`` in production).

Only ``sub`` and ``email`` (plus whether the email is verified) are taken from a
token. Roles, tenants and permissions in tokens are ignored; PostgreSQL decides.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from app.core.settings import AuthMode, Settings

ASYMMETRIC_ALGORITHMS = frozenset({"RS256", "ES256", "EdDSA"})
MAX_TOKEN_BYTES = 8192
DEV_ISSUER = "nexus-dev"
DEV_TOKEN_TTL_SECONDS = 3600
# Namespace for deriving stable development user IDs from email addresses.
DEV_SUBJECT_NAMESPACE = uuid.UUID("6f1d3b8e-2c4a-4e7b-9a51-0c9d8e7f6a5b")


class AuthFailure(StrEnum):
    """Why a token was rejected. Logged; clients only see a generic 401."""

    MALFORMED = "malformed"
    UNSUPPORTED_ALGORITHM = "unsupported_algorithm"
    UNKNOWN_KEY = "unknown_key"
    BAD_SIGNATURE = "bad_signature"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    WRONG_ISSUER = "wrong_issuer"
    WRONG_AUDIENCE = "wrong_audience"
    INVALID_CLAIMS = "invalid_claims"
    KEYS_UNAVAILABLE = "keys_unavailable"


class AuthError(Exception):
    def __init__(self, reason: AuthFailure) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class Identity:
    """The verified facts NEXUS takes from a token."""

    user_id: uuid.UUID
    email: str
    email_verified: bool
    display_name: str | None
    session_hash: bytes  # SHA-256 of issuer, subject and the provider's session ID


class AuthVerifier(Protocol):
    async def verify(self, token: str) -> Identity: ...

    async def close(self) -> None: ...


# --- shared claim policy ---------------------------------------------------------


def _header(token: str) -> dict[str, Any]:
    if not token or len(token) > MAX_TOKEN_BYTES or token.count(".") != 2:
        raise AuthError(AuthFailure.MALFORMED)
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise AuthError(AuthFailure.MALFORMED) from exc
    if not isinstance(header.get("alg"), str):
        raise AuthError(AuthFailure.MALFORMED)
    return header


def _decode(
    token: str, key: Any, algorithm: str, *, issuer: str, audience: str, leeway: int
) -> dict[str, Any]:
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            key=key,
            algorithms=[algorithm],  # exactly one: the key's own algorithm
            issuer=issuer,
            audience=audience,
            leeway=leeway,
            options={
                "require": ["exp", "iat", "sub", "iss", "aud"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iat": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError(AuthFailure.EXPIRED) from exc
    except jwt.ImmatureSignatureError as exc:
        raise AuthError(AuthFailure.NOT_YET_VALID) from exc
    except jwt.InvalidIssuerError as exc:
        raise AuthError(AuthFailure.WRONG_ISSUER) from exc
    except jwt.InvalidAudienceError as exc:
        raise AuthError(AuthFailure.WRONG_AUDIENCE) from exc
    except jwt.InvalidAlgorithmError as exc:
        raise AuthError(AuthFailure.UNSUPPORTED_ALGORITHM) from exc
    except jwt.InvalidSignatureError as exc:
        raise AuthError(AuthFailure.BAD_SIGNATURE) from exc
    except jwt.MissingRequiredClaimError as exc:
        raise AuthError(AuthFailure.INVALID_CLAIMS) from exc
    except jwt.PyJWTError as exc:
        raise AuthError(AuthFailure.MALFORMED) from exc
    return claims


def _email_verified(claims: Mapping[str, Any]) -> bool:
    if claims.get("email_verified") is True:
        return True
    metadata = claims.get("user_metadata")
    return isinstance(metadata, Mapping) and metadata.get("email_verified") is True


def _display_name(claims: Mapping[str, Any]) -> str | None:
    metadata = claims.get("user_metadata")
    candidates = [claims.get("name")]
    if isinstance(metadata, Mapping):
        candidates += [metadata.get("full_name"), metadata.get("name")]
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()[:120]
    return None


def identity_from_claims(claims: Mapping[str, Any]) -> Identity:
    try:
        user_id = uuid.UUID(str(claims["sub"]))
    except (KeyError, ValueError) as exc:
        raise AuthError(AuthFailure.INVALID_CLAIMS) from exc
    email = claims.get("email")
    if not isinstance(email, str) or "@" not in email or not 3 <= len(email) <= 320:
        raise AuthError(AuthFailure.INVALID_CLAIMS)
    if claims.get("is_anonymous") is True:  # Supabase anonymous sign-ins are not accounts
        raise AuthError(AuthFailure.INVALID_CLAIMS)
    session = claims.get("session_id") or claims.get("sid") or claims.get("iat")
    material = f"{claims.get('iss')}\x1f{user_id}\x1f{session}".encode()
    return Identity(
        user_id=user_id,
        email=email.strip().lower(),
        email_verified=_email_verified(claims),
        display_name=_display_name(claims),
        session_hash=hashlib.sha256(material).digest(),
    )


# --- JWKS ------------------------------------------------------------------------


class JwksVerifier:
    """Verifies asymmetric tokens with keys fetched from ``jwks_url``.

    Keys are cached for ``cache_seconds``. An unknown ``kid`` triggers at most one
    refresh per ``min_refresh_seconds`` so a flood of forged key IDs cannot turn
    into a flood of requests to the provider.
    """

    def __init__(
        self,
        *,
        jwks_url: str,
        issuer: str,
        audience: str,
        leeway: int,
        cache_seconds: int,
        client: httpx.AsyncClient | None = None,
        min_refresh_seconds: float = 30.0,
    ) -> None:
        self._url = jwks_url
        self._issuer = issuer
        self._audience = audience
        self._leeway = leeway
        self._cache_seconds = cache_seconds
        self._min_refresh = min_refresh_seconds
        self._client = client or httpx.AsyncClient(timeout=5.0, follow_redirects=False)
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at = float("-inf")
        self._lock = asyncio.Lock()

    async def _refresh(self, *, force: bool) -> None:
        async with self._lock:
            age = time.monotonic() - self._fetched_at
            if (not force and age < self._cache_seconds) or (force and age < self._min_refresh):
                return
            try:
                response = await self._client.get(self._url)
                response.raise_for_status()
                document = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                if not self._keys:
                    raise AuthError(AuthFailure.KEYS_UNAVAILABLE) from exc
                return  # keep serving the cached keys
            keys: dict[str, jwt.PyJWK] = {}
            for entry in document.get("keys", []) if isinstance(document, dict) else []:
                if not isinstance(entry, dict) or entry.get("use", "sig") != "sig":
                    continue
                try:
                    key = jwt.PyJWK(entry)
                except jwt.PyJWTError:
                    continue  # unsupported key types are ignored, not fatal
                if key.key_id and key.algorithm_name in ASYMMETRIC_ALGORITHMS:
                    keys[key.key_id] = key
            self._keys = keys
            self._fetched_at = time.monotonic()

    async def verify(self, token: str) -> Identity:
        header = _header(token)
        if header["alg"] not in ASYMMETRIC_ALGORITHMS:
            raise AuthError(AuthFailure.UNSUPPORTED_ALGORITHM)
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthError(AuthFailure.UNKNOWN_KEY)
        await self._refresh(force=False)
        if kid not in self._keys:
            await self._refresh(force=True)
        key = self._keys.get(kid)
        if key is None:
            raise AuthError(AuthFailure.UNKNOWN_KEY)
        if header["alg"] != key.algorithm_name:  # algorithm confusion
            raise AuthError(AuthFailure.UNSUPPORTED_ALGORITHM)
        claims = _decode(
            token,
            key.key,
            key.algorithm_name,
            issuer=self._issuer,
            audience=self._audience,
            leeway=self._leeway,
        )
        return identity_from_claims(claims)

    async def close(self) -> None:
        await self._client.aclose()


# --- HS256 -----------------------------------------------------------------------


class Hs256Verifier:
    def __init__(self, *, secret: str, issuer: str, audience: str, leeway: int) -> None:
        self._secret = secret
        self._issuer = issuer
        self._audience = audience
        self._leeway = leeway

    async def verify(self, token: str) -> Identity:
        header = _header(token)
        if header["alg"] != "HS256":
            raise AuthError(AuthFailure.UNSUPPORTED_ALGORITHM)
        claims = _decode(
            token,
            self._secret,
            "HS256",
            issuer=self._issuer,
            audience=self._audience,
            leeway=self._leeway,
        )
        return identity_from_claims(claims)

    async def close(self) -> None:
        return None


# --- development signer ------------------------------------------------------------


class DevSigner:
    """Issues and verifies ES256 tokens with an in-memory key (development and test).

    The key is generated per process, so tokens stop working when the API
    restarts. User IDs are derived from the email address, so the same email
    always maps to the same user.
    """

    KEY_ID = "nexus-dev"

    def __init__(self, *, audience: str, leeway: int) -> None:
        self._private = ec.generate_private_key(ec.SECP256R1())
        self._audience = audience
        self._leeway = leeway

    @staticmethod
    def subject_for(email: str) -> uuid.UUID:
        return uuid.uuid5(DEV_SUBJECT_NAMESPACE, email.strip().lower())

    def issue(
        self,
        email: str,
        *,
        display_name: str | None = None,
        email_verified: bool = True,
        ttl_seconds: int = DEV_TOKEN_TTL_SECONDS,
        extra_claims: Mapping[str, Any] | None = None,
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": DEV_ISSUER,
            "aud": self._audience,
            "sub": str(self.subject_for(email)),
            "email": email.strip().lower(),
            "email_verified": email_verified,
            "iat": now,
            "exp": now + ttl_seconds,
            "session_id": str(uuid.uuid4()),
        }
        if display_name:
            claims["name"] = display_name
        claims.update(extra_claims or {})
        return jwt.encode(claims, self._private, algorithm="ES256", headers={"kid": self.KEY_ID})

    async def verify(self, token: str) -> Identity:
        header = _header(token)
        if header["alg"] != "ES256":
            raise AuthError(AuthFailure.UNSUPPORTED_ALGORITHM)
        if header.get("kid") != self.KEY_ID:
            raise AuthError(AuthFailure.UNKNOWN_KEY)
        claims = _decode(
            token,
            self._private.public_key(),
            "ES256",
            issuer=DEV_ISSUER,
            audience=self._audience,
            leeway=self._leeway,
        )
        return identity_from_claims(claims)

    async def close(self) -> None:
        return None


def build_verifier(settings: Settings) -> AuthVerifier:
    leeway = settings.auth_clock_skew_seconds
    if settings.auth_mode is AuthMode.DEV:
        return DevSigner(audience=settings.auth_audience, leeway=leeway)
    issuer = settings.auth_issuer or ""
    if settings.auth_mode is AuthMode.HS256:
        secret = settings.auth_hs256_secret
        assert secret is not None
        return Hs256Verifier(
            secret=secret.get_secret_value(),
            issuer=issuer,
            audience=settings.auth_audience,
            leeway=leeway,
        )
    assert settings.auth_jwks_url is not None
    return JwksVerifier(
        jwks_url=str(settings.auth_jwks_url),
        issuer=issuer,
        audience=settings.auth_audience,
        leeway=leeway,
        cache_seconds=settings.auth_jwks_cache_seconds,
    )
