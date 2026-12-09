# ADR-004: Administrators do not read content by default; audited elevation

- Status: **Accepted** (Phase 0, owner decision 2026-12-09)
- Phase: 3

## Context

Many products let organization admins read everything. For a knowledge base holding HR, legal and finance documents, that turns every admin account into a single point of total disclosure and weakens the least-privilege story NEXUS is meant to demonstrate.

## Decision

- Organization roles grant **administrative** capabilities only. `read` on content comes from ownership, grants, classification defaults or elevation — never from the org role itself.
- `manage` (edit metadata, ACLs, lifecycle) is independent of `read`. Admins can see titles and metadata of documents they cannot read, because they need them to manage access; they cannot see chunks, previews, downloads or citations.
- Exceptional access uses **elevations**: owner/admin only, one document or collection, `read` only, required reason, default 1 h, maximum 24 h (database constraint), expiry checked at query time, revocable, fully audited, visible to document owners and all admins. Explicit deny still wins over elevation.
- The ACL editor rejects changes that would grant the acting user `read` they did not have (self-grant guard), including via groups or departments.

## Consequences

- Clear demo: an HR admin reads compensation data through a grant; an IT admin managing the same organization cannot, unless they take an elevation that is visible in access review.
- More complex UI: the admin documents view must show "managed, not readable" states explicitly.
- Residual risk documented in the threat model: owners control policy and can circumvent controls in ways that are logged but not prevented.
