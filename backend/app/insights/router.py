"""Advanced features (Phase 9): knowledge gaps, feedback analytics, detected conflicts,
freshness, discovery, bookmarks and permission-respecting exports.

Privacy rules that shape this module:
* administrators are not automatic readers, so anything derived from content (conflict
  summaries, question text) is shown to an administrator only when they could read the
  underlying sources themselves, or, for question text, when several users asked it;
* every list is computed under the caller's current permissions at request time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.access import engine
from app.answering.router import _render
from app.api.common import InputModel
from app.api.csv import to_csv
from app.auth.dependencies import Authenticated
from app.core.ids import uuid7
from app.db.models import (
    Bookmark,
    Conversation,
    Document,
    DocumentVersion,
    Message,
    VersionEmbedding,
)
from app.orgs.access import Capability, not_found, org_transaction
from app.retrieval.authorized import authorized_among
from app.retrieval.service import Filters, Params, search

router = APIRouter(prefix="/orgs", tags=["insights"])

_GAPS = """
WITH asked AS (
  SELECT a.created_at, c.user_id,
         lower(regexp_replace(btrim(u.content), '\\s+', ' ', 'g')) AS question
  FROM nexus.messages a
  JOIN nexus.conversations c ON c.org_id = a.org_id AND c.id = a.conversation_id
  JOIN LATERAL (
    SELECT content FROM nexus.messages u
    WHERE u.org_id = a.org_id AND u.conversation_id = a.conversation_id
      AND u.role = 'user' AND u.created_at <= a.created_at
    ORDER BY u.created_at DESC, u.id DESC LIMIT 1
  ) u ON true
  WHERE a.org_id = :org AND a.role = 'assistant' AND a.answer_mode = 'abstained'
    AND a.abstention_reason IN ('no_evidence', 'insufficient_evidence')
    AND a.created_at >= :since
)
SELECT question, COUNT(*) AS times, COUNT(DISTINCT user_id) AS users, MAX(created_at) AS last_seen
FROM asked GROUP BY question HAVING COUNT(DISTINCT user_id) >= :min_users
ORDER BY times DESC, last_seen DESC LIMIT 50
"""

_FEEDBACK = """
SELECT f.rating, COALESCE(f.category, 'none') AS category,
       COALESCE(m.answer_mode, 'unknown') AS answer_mode, COUNT(*) AS n
FROM nexus.feedback f JOIN nexus.messages m ON m.org_id = f.org_id AND m.id = f.message_id
WHERE f.org_id = :org AND f.created_at >= :since GROUP BY 1, 2, 3 ORDER BY n DESC
"""


class Gap(BaseModel):
    question: str
    times: int
    users: int
    last_seen: datetime


class GapsOut(BaseModel):
    window_days: int
    min_users: int
    gaps: list[Gap]
    note: str


class FeedbackRow(BaseModel):
    rating: str
    category: str
    answer_mode: str
    count: int


class FeedbackOut(BaseModel):
    window_days: int
    rows: list[FeedbackRow]
    helpful: int
    not_helpful: int


class ConflictOut(BaseModel):
    message_id: UUID
    summary: str
    label: str
    documents: list[str]
    detected_at: datetime


class ConflictsOut(BaseModel):
    conflicts: list[ConflictOut]
    hidden: int


class FreshnessItem(BaseModel):
    document_id: UUID
    title: str
    reason: str
    processing_status: str
    version_no: int
    version_created_at: datetime


class DiscoverItem(BaseModel):
    document_id: UUID
    title: str
    section_path: list[str]
    snippet: str
    score: float


class DiscoverOut(BaseModel):
    strategy: str
    semantic: bool
    degraded: dict[str, Any] | None = None
    items: list[DiscoverItem]


class BookmarkIn(InputModel):
    document_id: UUID
    note: Annotated[str, Field(max_length=500)] | None = None


class BookmarkOut(BaseModel):
    id: UUID
    document_id: UUID
    title: str
    note: str | None
    created_at: datetime


def _since(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


@router.get("/{org_id}/insights/knowledge-gaps")
async def knowledge_gaps(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    days: Annotated[int, Query(ge=1, le=180)] = 30,
    min_users: Annotated[int, Query(ge=2, le=50)] = 2,
) -> GapsOut:
    """Questions that went unanswered, shown only when at least ``min_users`` different
    people asked them (so an administrator cannot read one person's private question)."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        rows = (
            await ctx.session.execute(
                text(_GAPS), {"org": org_id, "since": _since(days), "min_users": min_users}
            )
        ).all()
    return GapsOut(
        window_days=days,
        min_users=min_users,
        gaps=[
            Gap(question=r.question, times=r.times, users=r.users, last_seen=r.last_seen)
            for r in rows
        ],
        note=f"Only questions asked by at least {min_users} different people are listed.",
    )


@router.get("/{org_id}/insights/feedback")
async def feedback_analytics(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    days: Annotated[int, Query(ge=1, le=180)] = 30,
) -> FeedbackOut:
    """Counts only; free-text comments are never aggregated or shown here."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        rows = (
            await ctx.session.execute(text(_FEEDBACK), {"org": org_id, "since": _since(days)})
        ).all()
    out = [
        FeedbackRow(rating=r.rating, category=r.category, answer_mode=r.answer_mode, count=r.n)
        for r in rows
    ]
    return FeedbackOut(
        window_days=days,
        rows=out,
        helpful=sum(r.count for r in out if r.rating == "up"),
        not_helpful=sum(r.count for r in out if r.rating == "down"),
    )


@router.get("/{org_id}/insights/conflicts")
async def detected_conflicts(request: Request, user: Authenticated, org_id: UUID) -> ConflictsOut:
    """Conflicts that answers reported ("detected", not proven), newest first. An
    administrator sees one only if they can read every source it cites."""
    async with org_transaction(request, user, org_id, Capability.ADMIN) as ctx:
        messages = (
            await ctx.session.scalars(
                select(Message)
                .where(
                    Message.org_id == org_id,
                    Message.role == "assistant",
                    Message.answer["conflicts"].isnot(None),
                    text("jsonb_array_length(answer->'conflicts') > 0"),
                )
                .order_by(Message.created_at.desc())
                .limit(100)
            )
        ).all()
        shown: list[ConflictOut] = []
        hidden = 0
        for m in messages:
            answer: dict[str, Any] = m.answer or {}
            passages = {p["marker"]: p for p in answer.get("passages", [])}
            for c in answer.get("conflicts", []):
                cited = [passages[k] for k in c.get("markers", []) if k in passages]
                versions = [UUID(p["version_id"]) for p in cited]
                readable = set(await authorized_among(ctx.session, user.id, org_id, versions))
                if not cited or set(versions) - readable:
                    hidden += 1
                    continue
                shown.append(
                    ConflictOut(
                        message_id=m.id,
                        summary=c["summary"],
                        label="detected",
                        documents=sorted({p["title"] for p in cited}),
                        detected_at=m.created_at,
                    )
                )
    return ConflictsOut(conflicts=shown[:50], hidden=hidden)


@router.get("/{org_id}/insights/freshness")
async def freshness(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    stale_days: Annotated[int, Query(ge=1, le=3650)] = 180,
) -> list[FreshnessItem]:
    """Documents (that the caller may list) whose current version is old, failed, or
    has no vectors from the configured embedding model."""
    embedder = request.app.state.resources.embedder
    cutoff = datetime.now(UTC) - timedelta(days=stale_days)
    async with org_transaction(request, user, org_id) as ctx:
        rows = (
            await ctx.session.execute(
                select(Document, DocumentVersion)
                .join(DocumentVersion, DocumentVersion.id == Document.current_version_id)
                .where(
                    Document.org_id == org_id,
                    Document.lifecycle_status == "active",
                    engine.visible_expr(user.id),
                )
                .order_by(DocumentVersion.created_at)
                .limit(500)
            )
        ).all()
        embedded: set[UUID] = set()
        if embedder is not None and rows:
            embedded = set(
                (
                    await ctx.session.scalars(
                        select(VersionEmbedding.version_id).where(
                            VersionEmbedding.org_id == org_id,
                            VersionEmbedding.embedding_key == embedder.identity.key,
                            VersionEmbedding.version_id.in_([v.id for _, v in rows]),
                        )
                    )
                ).all()
            )
    out: list[FreshnessItem] = []
    for doc, version in rows:
        status = version.processing_status.value
        if status in {"failed", "dead"}:
            reason = "processing failed"
        elif (
            embedder is not None
            and status in {"completed", "partially_processed"}
            and version.id not in embedded
        ):
            reason = "reindex needed (no vectors for the configured model)"
        elif version.created_at < cutoff:
            reason = f"not updated for {stale_days}+ days"
        else:
            continue
        out.append(
            FreshnessItem(
                document_id=doc.id,
                title=doc.title,
                reason=reason,
                processing_status=status,
                version_no=version.version_no,
                version_created_at=version.created_at,
            )
        )
    return out


@router.get("/{org_id}/discover")
async def discover(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    q: Annotated[str, Query(min_length=1, max_length=300)],
) -> DiscoverOut:
    """Related documents among those the caller can read. Semantic when an embedding model
    is configured; keyword (BM25) otherwise, and the response says which."""
    resources = request.app.state.resources
    semantic = resources.embedder is not None and resources.chunk_vectors is not None
    s = resources.settings
    async with org_transaction(request, user, org_id) as ctx:
        outcome = await search(
            ctx.session,
            org_id=org_id,
            user_id=user.id,
            query=q,
            strategy="hybrid" if semantic else "bm25",
            top_k=30,
            params=Params(s.retrieval_k1, s.retrieval_b, s.retrieval_candidates, s.retrieval_rrf_k),
            filters=Filters(),
            vectors=resources.chunk_vectors,
            embedder=resources.embedder,
            reranker=resources.reranker,
        )
    seen: dict[UUID, DiscoverItem] = {}
    for p in outcome.passages:
        seen.setdefault(
            p.document_id,
            DiscoverItem(
                document_id=p.document_id,
                title=p.document_title,
                section_path=p.section_path,
                snippet=p.text[:200],
                score=p.score,
            ),
        )
    return DiscoverOut(
        strategy=outcome.strategy,
        semantic=outcome.strategy != "bm25",
        degraded=outcome.degraded,
        items=list(seen.values()),
    )


# --- bookmarks ---------------------------------------------------------------------------


@router.put("/{org_id}/bookmarks", status_code=204)
async def add_bookmark(
    request: Request, user: Authenticated, org_id: UUID, body: BookmarkIn
) -> Response:
    async with org_transaction(request, user, org_id) as ctx:
        visible = await ctx.session.scalar(
            select(Document.id).where(
                Document.org_id == org_id,
                Document.id == body.document_id,
                engine.visible_expr(user.id),
            )
        )
        if visible is None:
            raise not_found("document")
        stmt = insert(Bookmark).values(
            id=uuid7(), org_id=org_id, user_id=user.id, document_id=body.document_id, note=body.note
        )
        await ctx.session.execute(
            stmt.on_conflict_do_update(
                constraint="bookmarks_user_document_key", set_={"note": stmt.excluded.note}
            )
        )
    return Response(status_code=204)


@router.get("/{org_id}/bookmarks")
async def list_bookmarks(request: Request, user: Authenticated, org_id: UUID) -> list[BookmarkOut]:
    """Only bookmarks whose document the caller can still list: revocation hides them."""
    async with org_transaction(request, user, org_id) as ctx:
        rows = (
            await ctx.session.execute(
                select(Bookmark, Document.title)
                .join(
                    Document,
                    (Document.org_id == Bookmark.org_id) & (Document.id == Bookmark.document_id),
                )
                .where(
                    Bookmark.org_id == org_id,
                    Bookmark.user_id == user.id,
                    Document.lifecycle_status == "active",
                    engine.visible_expr(user.id),
                )
                .order_by(Bookmark.created_at.desc())
            )
        ).all()
        return [
            BookmarkOut(
                id=b.id,
                document_id=b.document_id,
                title=title,
                note=b.note,
                created_at=b.created_at,
            )
            for b, title in rows
        ]


@router.delete("/{org_id}/bookmarks/{document_id}", status_code=204)
async def remove_bookmark(
    request: Request, user: Authenticated, org_id: UUID, document_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id) as ctx:
        await ctx.session.execute(
            text(
                "DELETE FROM nexus.bookmarks WHERE org_id = :org AND user_id = :user "
                "AND document_id = :doc"
            ),
            {"org": org_id, "user": user.id, "doc": document_id},
        )
    return Response(status_code=204)


# --- exports -----------------------------------------------------------------------------


def _csv_response(body: str, filename: str) -> Response:
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{org_id}/conversations/{conversation_id}/export")
async def export_conversation(
    request: Request, user: Authenticated, org_id: UUID, conversation_id: UUID
) -> Response:
    """Your own conversation as CSV. It goes through the same redaction as reading it, so a
    source you can no longer access never appears in an export."""
    async with org_transaction(request, user, org_id) as ctx:
        conv = await ctx.session.scalar(
            select(Conversation).where(
                Conversation.org_id == org_id,
                Conversation.id == conversation_id,
                Conversation.user_id == user.id,
                Conversation.deleted_at.is_(None),
            )
        )
        if conv is None:
            raise not_found("conversation")
        messages = list(
            (
                await ctx.session.scalars(
                    select(Message)
                    .where(Message.org_id == org_id, Message.conversation_id == conversation_id)
                    .order_by(Message.created_at, Message.id)
                )
            ).all()
        )
        rendered = await _render(ctx, user.id, messages)
    rows = []
    for m in rendered:
        titles = sorted({p["title"] for p in (m.answer or {}).get("passages", [])})
        rows.append(
            [m.created_at.isoformat(), m.role, m.answer_mode or "", m.content, "; ".join(titles)]
        )
    return _csv_response(
        to_csv(["time", "role", "answer_mode", "content", "sources"], rows), "conversation.csv"
    )


@router.get("/{org_id}/documents-export")
async def export_documents(request: Request, user: Authenticated, org_id: UUID) -> Response:
    """The documents you can list (metadata only), as CSV."""
    async with org_transaction(request, user, org_id) as ctx:
        docs = (
            await ctx.session.scalars(
                select(Document)
                .where(
                    Document.org_id == org_id,
                    Document.lifecycle_status == "active",
                    engine.visible_expr(user.id),
                )
                .order_by(Document.title)
                .limit(10_000)
            )
        ).all()
    rows = [
        [d.id, d.title, d.classification.value, ",".join(d.tags), d.updated_at.isoformat()]
        for d in docs
    ]
    return _csv_response(
        to_csv(["id", "title", "classification", "tags", "updated_at"], rows), "documents.csv"
    )
