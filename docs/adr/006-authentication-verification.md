# ADR-006: JWT verification via JWKS; guarded local dev signer

- Status: **Accepted** (Phase 0)
- Phase: 2

## Context

Supabase Auth handles sign-up, sign-in, email verification and password reset. The backend must verify its tokens. Development and CI cannot reach Supabase from this environment, and tests need deterministic users.

## Decision

- `AuthVerifier` interface returning a verified `Identity(sub, email, email_verified)`.
- **Production**: `JwksVerifier` — fetches and caches the provider's JWKS, accepts only asymmetric algorithms on an allow-list, checks `exp`, `nbf`, `iat`, `iss`, `aud`, clock skew ≤ 60 s, rejects unverified emails for organization actions. (If the Supabase project still uses a shared HS256 secret, an `HS256Verifier` is supported, with the secret only on the server.)
- **Development / CI**: `DevSigner` issues and verifies tokens with a locally generated key. The application **refuses to start** if `AUTH_MODE=dev` and `ENV=production`, and the dev token endpoint is not registered outside `ENV=development|test`.
- The backend never trusts role, tenant or permission claims in the token; it reads only `sub` and `email`, and resolves everything else from PostgreSQL.
- Users are provisioned in `nexus.users` on first authenticated request (upsert by `sub`).

## Consequences

- Real sign-up flows are verified against a real Supabase project in Phase 12 (or earlier, if this environment is allowed to reach it).
- Swapping to another OIDC provider (SSO) means adding a verifier configuration, not changing authorization.
