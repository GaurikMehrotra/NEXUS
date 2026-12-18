# NEXUS Authorization Model

Status: **Phase 0 — approved design, not yet implemented.**
Decisions recorded: [ADR-003](../adr/003-query-time-authorized-version-set.md), [ADR-004](../adr/004-admin-content-separation-and-elevation.md), [ADR-007](../adr/007-rls-and-database-roles.md).

PostgreSQL is the single authority for every access decision. The vector index (pgvector, in the same database) never decides access, and neither do the reranker, the LLM and the frontend never decide access.

---

## 1. Concepts

| Concept | Definition |
|---|---|
| **Organization** | The tenant boundary. No query, cache entry, index filter or log view ever spans organizations. |
| **Membership** | `(org, user, role, department, status)`. Only `status = active` memberships grant anything. |
| **Org role** | `owner`, `admin`, `manager`, `member`, `viewer`. Grants **administrative** capabilities. Org roles never grant content reading by themselves. |
| **Principal** | Something a grant can name: `user:<id>`, `group:<id>`, `department:<id>`, `role:<role>`. |
| **Resource** | `collection` or `document`. Documents belong to exactly one collection. |
| **Permission** | `read` (see content: chunks, previews, downloads, citations), `contribute` (upload documents / new versions), `manage` (edit metadata, ACLs, archive, delete). **Permissions are independent: `manage` does not imply `read`.** |
| **Grant** | `(resource, principal, permission, effect)` with `effect ∈ {allow, deny}`. Revoked grants keep a `revoked_at` for history. |
| **Classification** | `public`, `internal`, `confidential`, `restricted`. Controls default visibility and whether collection grants are inherited. |
| **Elevation** | A time-limited, reason-bearing, audited `read` grant that an owner/admin takes for exceptional access to a specific document or collection. |

---

## 2. Separation of administration from content

Owners and admins **administer**; they do not automatically **read**.

| Capability | Owner | Admin | Manager | Member | Viewer |
|---|---|---|---|---|---|
| Ask / search (only readable content) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Read document content | only through grants, classification, ownership or elevation | same | same | same | same |
| See titles/metadata of documents they cannot read | ✓ (needed to manage) | ✓ | managed collections only | ✗ | ✗ |
| Create collections | ✓ | ✓ | ✓ (becomes collection manager) | ✗ | ✗ |
| Upload / new version | where they hold `contribute` | where they hold `contribute` | managed collections | where they hold `contribute` | ✗ (cannot hold `contribute`) |
| Edit document / collection ACLs | ✓ (implicit `manage` on all) | ✓ (implicit `manage` on all) | managed collections | documents they own | ✗ |
| Archive / restore / permanently delete documents | ✓ | ✓ | managed collections | own documents (archive only) | ✗ |
| Manage members, roles, groups, departments, invitations | ✓ | ✓ (cannot change owners) | ✗ | ✗ | ✗ |
| View audit log, access review, usage | ✓ | ✓ | ✗ | ✗ | ✗ |
| Retrieval configuration, evaluation runs | ✓ | ✓ | ✗ | ✗ | ✗ |
| Take an elevation | ✓ | ✓ | ✗ | ✗ | ✗ |
| Delete organization, transfer ownership | ✓ | ✗ | ✗ | ✗ | ✗ |

Guard rails that keep the separation meaningful:

1. **No self-grant through the ACL editor.** A grant, group membership or department change whose effect is to give the acting user `read` on content they could not read before is **rejected** with a pointer to the elevation flow. This is computed by comparing the actor's authorized set before and after the change, inside the same transaction.
2. **Every administrative change is audited** with before/after values (no content).
3. **Access review** lists all active elevations and all administrative changes that affected the actor's own access.

Residual risk, stated plainly: owners control the organization's policy and could, for example, create a second account and grant it access. The design makes such actions visible and attributable; it does not make them impossible. Real-world mitigations (two-person approval, external audit export) are listed as future work.

---

## 3. Elevation (exceptional administrative access)

| Property | Rule |
|---|---|
| Who | Active `owner` or `admin` |
| Scope | One document **or** one collection, `read` only |
| Reason | Required, 10–500 characters, stored and shown in access review |
| Duration | Default 1 hour, maximum 24 hours (database `CHECK` constraint) |
| Expiry | Enforced at **query time** (`expires_at > now()`), not by a cleanup job |
| Revocation | Any owner/admin can revoke early; the grantee can end their own |
| Audit | `elevation.granted`, `elevation.revoked`, `elevation.expired` (recorded lazily on first check after expiry), and every content access while elevated is tagged `via_elevation = true` |
| Deny interaction | **Explicit deny still wins.** To override a deny, the deny itself must be removed through the audited ACL editor |
| Visibility | The document owner and all admins can see active elevations on their documents |

---

## 4. Decision procedure

`can_read(user, document)` — evaluated in PostgreSQL. Steps are applied in order; the first that returns ends evaluation.

| # | Check | Result |
|---|---|---|
| 1 | User has an **active** membership in the document's organization | otherwise **DENY** (surface as 404) |
| 2 | Document `lifecycle_status = active` | otherwise **DENY** (archived, deleting and deleted content is never readable; admins see metadata only) |
| 3 | Any active **deny** grant for `read` matching any of the user's principals, on the document, or on its collection when the document inherits | **DENY** |
| 4 | Active, unexpired **elevation** for the user covering the document or its collection | **ALLOW** (tagged `via_elevation`) |
| 5 | User is the document's **owner** | **ALLOW** |
| 6 | Active **allow** grant for `read` on the document matching any principal | **ALLOW** |
| 7 | Document inherits (`inherit_collection_acl = true`) **and** classification ≠ `restricted` **and** an active allow grant for `read` on the collection matches any principal | **ALLOW** |
| 8 | Classification is `public` or `internal` | **ALLOW** (all active members) |
| 9 | — | **DENY** (default deny) |

Classification semantics:

| Classification | Default readers | Collection grants inherited? |
|---|---|---|
| `public` | all active org members | yes |
| `internal` | all active org members | yes |
| `confidential` | nobody by default | yes |
| `restricted` | nobody by default | **no** — document-level grants only |

`public` and `internal` behave the same inside an organization today; `public` is reserved for future external sharing and is labelled differently in the UI.

`can_contribute` and `can_manage` follow the same structure with their own permission, plus the implicit `manage` for owners/admins and collection managers. Viewers can never hold `contribute` or `manage` (enforced on grant creation).

---

## 5. The authorized version set

Retrieval does not evaluate `can_read` per candidate. It computes, once per request, the **authorized version set**:

```text
V(user, org) = { d.current_version_id
                 | d ∈ documents(org),
                   can_read(user, d),
                   version(d.current_version_id).processing_status = 'completed' }
```

Implemented as a single SQL query (a set-returning function in the `access` module), executed in the request transaction. `V` is:

- the **vector filter** for dense search (`version_id ∈ V`, plus `org_id` and the configured model's `embedding_key`, under row-level security);
- the **corpus** for BM25 (term statistics are computed over `V` only — see [ADR-002](../adr/002-exact-bm25-in-postgres.md));
- re-checked against candidates after fusion (defense in depth);
- re-checked for every citation before the response is returned.

Because permissions are not copied into vector rows, a revocation, deletion or new version takes effect on the **next request** without any index update. Scaling limit and migration path are discussed in [ADR-003](../adr/003-query-time-authorized-version-set.md).

---

## 6. Enforcement points

| # | Point | Mechanism |
|---|---|---|
| 1 | Authenticate | Verify JWT signature (JWKS), `exp`, `nbf`, `iss`, `aud`; map `sub` to `users` |
| 2 | Resolve tenant | `org_id` from the URL path is a selector; active membership verified in PostgreSQL. Body/query `org_id`, `role`, `tenant` fields are never read for authorization |
| 3 | Set DB context | `SET LOCAL app.user_id`, `app.org_id` in the request transaction; RLS policies key on them |
| 4 | Dense retrieval | `chunk_embeddings` filter `org_id = X AND embedding_key = K AND version_id = ANY(V)`, with forced RLS on the table |
| 5 | Keyword retrieval | BM25 SQL joins only chunks whose `version_id ∈ V` |
| 6 | Candidate revalidation | After fusion: every candidate's `version_id ∈ V` (recomputed in same snapshot); failures dropped and counted in trace |
| 7 | Text loading | Chunk text is loaded from PostgreSQL only for revalidated candidates. Vector search never returns text (the table has none) |
| 8 | Reranker / LLM input | Built only from step-7 text |
| 9 | Citation validation | Each cited chunk ∈ authorized passages for this request |
| 10 | Response / history | On every history read, cited versions are re-checked; answers with unreadable sources are redacted |
| 11 | Downloads and previews | `can_read` checked; signed URLs expire in ≤ 5 minutes and are generated per request |

---

## 7. Non-disclosure rules

- Resources the user cannot read respond **404**, identical to non-existent resources (not 403), for documents, versions, chunks, citations, traces and collections the user cannot see.
- Abstention never says "you don't have access"; it says the available evidence is insufficient. The reason category for a permission-filtered miss is the same as for no evidence.
- Search suggestions, autocomplete, "related documents", analytics "popular documents" and error messages are all computed over `V` (or over metadata the requester is allowed to see).
- Retrieval traces shown to non-admins include only chunks in the requester's **current** `V`.
- Counts are not leaked: "12 documents" in a collection counts only readable documents for non-admins.
- Timing: BM25 and dense search operate only on `V`, so response time does not depend on unreadable content in an exploitable way beyond corpus size per organization.

---

## 8. Caching rules

- No answer is cached across users.
- Any cache of `V` or retrieval results is keyed by `(org_id, user_id, organizations.acl_epoch)`. Every grant, membership, group, department, elevation, document lifecycle or version change bumps `acl_epoch` in the same transaction.
- Embeddings of query text may be cached by `(model, normalized_query_hash)`; they contain no document content.

---

## 9. Required negative tests (security test matrix)

Each row becomes at least one automated test, starting in the phase that introduces the feature. A phase cannot be merged with a failing row.

| ID | Scenario | Expected |
|---|---|---|
| AZ-01 | User of org A requests any org B resource by ID | 404 |
| AZ-02 | User of org A sends `org_id`/`tenant_id`/`role` of org B in body or query | ignored; still org A or 404 |
| AZ-03 | Member searches for the exact title of a confidential document | no result, no title, no snippet, no count change |
| AZ-04 | Member asks indirectly ("what is the CEO's salary band?") about confidential content | abstains; reason does not mention access |
| AZ-05 | Admin without grant searches confidential HR content | no results (admin ≠ reader) |
| AZ-06 | Admin takes elevation with reason | reads; audit shows grant + elevated access |
| AZ-07 | Elevation expires | next request cannot read; no job required |
| AZ-08 | Explicit deny on user, allow on their group | deny wins |
| AZ-09 | Restricted document, allow on its collection only | deny |
| AZ-10 | Grant revoked between two turns of a conversation | follow-up cannot retrieve; earlier answer redacted on reload |
| AZ-11 | Old citation ID replayed after revocation | 404 |
| AZ-12 | Document archived / tombstoned while its vector rows still exist | never retrieved |
| AZ-13 | New version processing (incomplete) | old version served; new one never visible until completed |
| AZ-14 | Unauthorized chunk text reaching reranker or generator | asserted impossible by spying on provider fakes in tests |
| AZ-15 | Admin adds themselves to a group with access via ACL editor | rejected (self-grant guard) |
| AZ-16 | Suspended membership with valid JWT | 404 for all org resources |
| AZ-17 | Viewer is given `contribute` | rejected |
| AZ-18 | Retrieval trace requested by another user | 404 |
| AZ-19 | Signed download URL used after expiry | storage denies |
| AZ-20 | RLS: query executed with `app.org_id` of org A cannot read org B rows even if app-layer filter is omitted | 0 rows |
