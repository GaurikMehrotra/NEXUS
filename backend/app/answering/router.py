"""Conversations, answers, feedback and the source viewer (Phase 6, ADR-009)."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from app.answering.prompt import PROMPT_VERSION
from app.answering.service import AnswerResult, generate_answer
from app.api.common import InputModel, Page, decode_cursor, encode_cursor
from app.audit import service as audit
from app.auth.dependencies import Authenticated
from app.core.context import current_request_id
from app.core.errors import ProblemError
from app.core.ids import uuid7
from app.core.ratelimit import limiter
from app.db.models import (
    Chunk,
    Conversation,
    Document,
    DocumentVersion,
    Feedback,
    Message,
    MessageCitation,
    UsageEvent,
)
from app.orgs.access import not_found, org_transaction
from app.retrieval.authorized import authorized_among

router = APIRouter(prefix="/orgs", tags=["answering"])

REDACTED = "This answer cited sources you can no longer access, so it is hidden."


# --- schemas ---------------------------------------------------------------------


class ConversationCreate(InputModel):
    title: Annotated[str, Field(min_length=1, max_length=200)] | None = None


class ConversationRename(InputModel):
    title: Annotated[str, Field(min_length=1, max_length=200)]


class AskRequest(InputModel):
    question: Annotated[str, Field(min_length=1, max_length=2000)]
    stream: bool = False


class FeedbackIn(InputModel):
    rating: Literal["up", "down"]
    category: (
        Literal[
            "incorrect", "missing_citation", "irrelevant", "outdated", "permission_problem", "other"
        ]
        | None
    ) = None
    comment: Annotated[str, Field(max_length=2000)] | None = None


class ConversationOut(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class CitationOut(BaseModel):
    id: UUID
    marker: str
    chunk_id: UUID
    document_id: UUID
    version_id: UUID
    support: str
    has_quote: bool


class MessageOut(BaseModel):
    id: UUID
    role: str
    content: str
    status: str
    answer_mode: str | None
    abstention_reason: str | None
    answer: dict[str, Any] | None
    citations: list[CitationOut]
    redacted: bool
    provider: str | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    latency_ms: int | None
    feedback: Literal["up", "down"] | None
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class SourceOut(BaseModel):
    citation_id: UUID
    document_id: UUID
    document_title: str
    version_id: UUID
    version_no: int
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    text: str
    quote_start: int | None
    quote_end: int | None


# --- helpers ---------------------------------------------------------------------


def _conv_out(c: Conversation) -> ConversationOut:
    return ConversationOut(id=c.id, title=c.title, created_at=c.created_at, updated_at=c.updated_at)


async def _own_conversation(ctx: Any, user_id: UUID, conversation_id: UUID) -> Conversation:
    # Conversations are private to their author; administrators do not read them.
    conv = await ctx.session.scalar(
        select(Conversation).where(
            Conversation.org_id == ctx.org_id,
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            Conversation.deleted_at.is_(None),
        )
    )
    if conv is None:
        raise not_found("conversation")
    return cast(Conversation, conv)


async def _render(ctx: Any, user_id: UUID, messages: list[Message]) -> list[MessageOut]:
    """Re-authorize history on every read: an answer whose cited sources the viewer can no
    longer read is redacted wholesale (AZ-10, AZ-11)."""
    ids = [m.id for m in messages]
    cites = (
        (
            await ctx.session.scalars(
                select(MessageCitation).where(
                    MessageCitation.org_id == ctx.org_id, MessageCitation.message_id.in_(ids)
                )
            )
        ).all()
        if ids
        else []
    )
    allowed = {
        str(v)
        for v in await authorized_among(
            ctx.session, user_id, ctx.org_id, list({c.version_id for c in cites})
        )
    }
    ratings = (
        dict(
            (
                await ctx.session.execute(
                    select(Feedback.message_id, Feedback.rating).where(
                        Feedback.org_id == ctx.org_id,
                        Feedback.user_id == user_id,
                        Feedback.message_id.in_(ids),
                    )
                )
            ).all()
        )
        if ids
        else {}
    )
    by_message: dict[UUID, list[MessageCitation]] = {}
    for c in cites:
        by_message.setdefault(c.message_id, []).append(c)
    out: list[MessageOut] = []
    for m in messages:
        mine = by_message.get(m.id, [])
        redacted = any(str(c.version_id) not in allowed for c in mine)
        out.append(
            MessageOut(
                id=m.id,
                role=m.role,
                content=REDACTED if redacted else m.content,
                status=m.status,
                answer_mode=m.answer_mode,
                abstention_reason=m.abstention_reason,
                answer=None if redacted else m.answer,
                citations=[]
                if redacted
                else [
                    CitationOut(
                        id=c.id,
                        marker=c.marker,
                        chunk_id=c.chunk_id,
                        document_id=c.document_id,
                        version_id=c.version_id,
                        support=c.support,
                        has_quote=c.quote_start is not None,
                    )
                    for c in mine
                ],
                redacted=redacted,
                provider=m.provider,
                model=m.model,
                input_tokens=m.input_tokens,
                output_tokens=m.output_tokens,
                cost_usd=float(m.cost_usd) if m.cost_usd is not None else None,
                latency_ms=m.latency_ms,
                feedback=ratings.get(m.id),
                created_at=m.created_at,
            )
        )
    return out


def _retrieval_query(question: str, previous: str | None) -> str:
    """Short follow-ups ("and for contractors?") borrow the previous question's terms."""
    if previous and len(question.split()) <= 4:
        return f"{previous} {question}"
    return question


async def _generate(
    request: Request, user: Any, org_id: UUID, question: str, previous: str | None
) -> AnswerResult:
    resources = request.app.state.resources
    async with org_transaction(request, user, org_id) as ctx:
        return await generate_answer(
            ctx.session,
            settings=resources.settings,
            generator=resources.generator,
            vectors=resources.chunk_vectors,
            embedder=resources.embedder,
            reranker=resources.reranker,
            org_id=org_id,
            user_id=user.id,
            request_id=current_request_id(),
            retrieval_query=_retrieval_query(question, previous),
            question=question,
        )


async def _finalize(
    request: Request, user: Any, org_id: UUID, message_id: UUID, result: AnswerResult
) -> bool:
    """Store the validated answer unless the message was stopped meanwhile."""
    async with org_transaction(request, user, org_id) as ctx:
        done = await ctx.session.execute(
            update(Message)
            .where(
                Message.org_id == org_id, Message.id == message_id, Message.status == "streaming"
            )
            .values(
                content=result.content,
                answer=result.answer,
                answer_mode=result.mode,
                abstention_reason=result.reason,
                status="complete",
                provider=result.provider,
                model=result.model,
                prompt_version=PROMPT_VERSION if result.provider else None,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cost_usd=result.cost_usd,
                latency_ms=result.latency_ms,
                retrieval_trace_id=result.trace_id,
            )
        )
        if done.rowcount != 1:  # type: ignore[attr-defined]
            return False
        for c in result.citations:
            ctx.session.add(
                MessageCitation(
                    id=uuid7(),
                    org_id=org_id,
                    message_id=message_id,
                    marker=c.marker,
                    chunk_id=c.chunk_id,
                    version_id=c.version_id,
                    document_id=c.document_id,
                    quote_start=c.quote_start,
                    quote_end=c.quote_end,
                    support=c.support,
                )
            )
        return True


async def _fail(request: Request, user: Any, org_id: UUID, message_id: UUID) -> None:
    async with org_transaction(request, user, org_id) as ctx:
        await ctx.session.execute(
            update(Message)
            .where(
                Message.org_id == org_id, Message.id == message_id, Message.status == "streaming"
            )
            .values(
                status="failed",
                answer_mode="abstained",
                abstention_reason="provider_unavailable",
                content="The answer service is unavailable right now. Please try again.",
            )
        )


async def _run(
    request: Request, user: Any, org_id: UUID, message_id: UUID, question: str, previous: str | None
) -> AsyncIterator[dict[str, Any]]:
    yield {"event": "status", "data": {"stage": "retrieving"}}
    try:
        result = await _generate(request, user, org_id, question, previous)
    except Exception:
        await _fail(request, user, org_id, message_id)
        raise
    yield {"event": "status", "data": {"stage": "validating"}}
    stored = await _finalize(request, user, org_id, message_id, result)
    async with org_transaction(request, user, org_id) as ctx:
        msg = await ctx.session.get(Message, message_id)
        assert msg is not None
        [rendered] = await _render(ctx, user.id, [msg])
    yield {"event": "final" if stored else "stopped", "data": rendered.model_dump(mode="json")}


def _sse(item: dict[str, Any]) -> bytes:
    return f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n".encode()


async def _enforce_budgets(ctx: Any, settings: Any, user_id: UUID) -> None:
    """Daily (UTC) limits, counted in the database so they hold across instances."""
    day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if settings.budget_questions_per_user_per_day:
        asked = await ctx.session.scalar(
            select(func.count())
            .select_from(Message)
            .join(
                Conversation,
                and_(
                    Conversation.org_id == Message.org_id,
                    Conversation.id == Message.conversation_id,
                ),
            )
            .where(
                Message.org_id == ctx.org_id,
                Message.role == "user",
                Message.created_at >= day,
                Conversation.user_id == user_id,
            )
        )
        if (asked or 0) >= settings.budget_questions_per_user_per_day:
            raise ProblemError(
                429, "You have reached today's question limit.", type_="budget-exceeded"
            )
    if settings.budget_generation_tokens_per_org_per_day:
        used = await ctx.session.scalar(
            select(
                func.coalesce(func.sum(UsageEvent.input_tokens + UsageEvent.output_tokens), 0)
            ).where(
                UsageEvent.org_id == ctx.org_id,
                UsageEvent.kind == "generation",
                UsageEvent.created_at >= day,
            )
        )
        if (used or 0) >= settings.budget_generation_tokens_per_org_per_day:
            raise ProblemError(
                429,
                "Your organization has used today's generation budget. Try again tomorrow.",
                type_="budget-exceeded",
            )


async def _ask(
    request: Request,
    user: Any,
    org_id: UUID,
    conversation_id: UUID,
    question: str,
    stream: bool,
    *,
    reuse_question: UUID | None = None,
) -> Response | MessageOut:
    settings = request.app.state.resources.settings
    limiter.check("ask", user.id, limit=settings.rate_limit_ask_per_minute)
    async with org_transaction(request, user, org_id) as ctx:
        conv = await _own_conversation(ctx, user.id, conversation_id)
        await _enforce_budgets(ctx, settings, user.id)
        previous = await ctx.session.scalar(
            select(Message.content)
            .where(
                Message.org_id == org_id,
                Message.conversation_id == conversation_id,
                Message.role == "user",
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(1)
        )
        now = datetime.now(UTC)
        if reuse_question is None:
            ctx.session.add(
                Message(
                    id=uuid7(),
                    org_id=org_id,
                    conversation_id=conversation_id,
                    role="user",
                    content=question,
                    created_at=now,
                )
            )
        assistant_id = uuid7()
        ctx.session.add(
            Message(
                id=assistant_id,
                org_id=org_id,
                conversation_id=conversation_id,
                role="assistant",
                status="streaming",
                created_at=now + timedelta(microseconds=1),
            )
        )
        conv.updated_at = datetime.now(UTC)
    # For regenerate the "previous" question is the one before the regenerated question.
    prior = None if reuse_question is not None else previous
    events = _run(request, user, org_id, assistant_id, question, prior)
    if stream:

        async def body() -> AsyncIterator[bytes]:
            yield _sse({"event": "message", "data": {"id": str(assistant_id)}})
            try:
                async for item in events:
                    yield _sse(item)
            except Exception:  # noqa: BLE001 - the stream must end with a well-formed event
                yield _sse(
                    {"event": "error", "data": {"detail": "The answer could not be produced."}}
                )

        return StreamingResponse(
            body(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
        )
    final: dict[str, Any] = {}
    async for item in events:
        final = item["data"]
    return MessageOut.model_validate(final)


# --- conversations -----------------------------------------------------------------


@router.post("/{org_id}/conversations", status_code=201)
async def create_conversation(
    request: Request, user: Authenticated, org_id: UUID, body: ConversationCreate
) -> ConversationOut:
    async with org_transaction(request, user, org_id) as ctx:
        conv = Conversation(
            id=uuid7(), org_id=org_id, user_id=user.id, title=body.title or "New conversation"
        )
        ctx.session.add(conv)
        await ctx.session.flush()
        await ctx.session.refresh(conv)
        return _conv_out(conv)


@router.get("/{org_id}/conversations")
async def list_conversations(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    q: Annotated[str | None, Field(max_length=200)] = None,
    cursor: str | None = None,
    limit: int = 25,
) -> Page[ConversationOut]:
    limit = max(1, min(limit, 100))
    async with org_transaction(request, user, org_id) as ctx:
        stmt = select(Conversation).where(
            Conversation.org_id == org_id,
            Conversation.user_id == user.id,
            Conversation.deleted_at.is_(None),
        )
        if q and q.strip():
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"
            asked = (
                select(Message.conversation_id)
                .where(
                    Message.org_id == org_id,
                    Message.role == "user",
                    Message.content.ilike(like, escape="\\"),
                )
                .scalar_subquery()
            )
            stmt = stmt.where(
                or_(Conversation.title.ilike(like, escape="\\"), Conversation.id.in_(asked))
            )
        after = decode_cursor(cursor, [datetime, UUID])
        if after:
            stmt = stmt.where(
                or_(
                    Conversation.updated_at < after[0],
                    and_(Conversation.updated_at == after[0], Conversation.id < after[1]),
                )
            )
        rows = (
            await ctx.session.scalars(
                stmt.order_by(Conversation.updated_at.desc(), Conversation.id.desc()).limit(
                    limit + 1
                )
            )
        ).all()
        more = len(rows) > limit
        rows = rows[:limit]
        return Page(
            items=[_conv_out(c) for c in rows],
            next_cursor=(
                encode_cursor([rows[-1].updated_at.isoformat(), str(rows[-1].id)]) if more else None
            ),
        )


@router.get("/{org_id}/conversations/{conversation_id}")
async def get_conversation(
    request: Request, user: Authenticated, org_id: UUID, conversation_id: UUID
) -> ConversationDetail:
    async with org_transaction(request, user, org_id) as ctx:
        conv = await _own_conversation(ctx, user.id, conversation_id)
        messages = list(
            (
                await ctx.session.scalars(
                    select(Message)
                    .where(Message.org_id == org_id, Message.conversation_id == conversation_id)
                    .order_by(Message.created_at, Message.id)
                )
            ).all()
        )
        return ConversationDetail(
            **_conv_out(conv).model_dump(), messages=await _render(ctx, user.id, messages)
        )


@router.patch("/{org_id}/conversations/{conversation_id}")
async def rename_conversation(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    conversation_id: UUID,
    body: ConversationRename,
) -> ConversationOut:
    async with org_transaction(request, user, org_id) as ctx:
        conv = await _own_conversation(ctx, user.id, conversation_id)
        conv.title = body.title
        conv.updated_at = datetime.now(UTC)
        await ctx.session.flush()
        return _conv_out(conv)


@router.delete("/{org_id}/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    request: Request, user: Authenticated, org_id: UUID, conversation_id: UUID
) -> Response:
    async with org_transaction(request, user, org_id) as ctx:
        conv = await _own_conversation(ctx, user.id, conversation_id)
        conv.deleted_at = datetime.now(UTC)
    return Response(status_code=204)


# --- messages ----------------------------------------------------------------------


@router.post("/{org_id}/conversations/{conversation_id}/messages", response_model=MessageOut)
async def ask(
    request: Request, user: Authenticated, org_id: UUID, conversation_id: UUID, body: AskRequest
) -> Any:
    """Ask a question. Every turn retrieves afresh under the caller's *current* permissions;
    nothing from earlier turns is reused as evidence. ``stream=true`` returns server-sent
    events: ``message`` (id), ``status``, then ``final`` (the validated answer)."""
    return await _ask(request, user, org_id, conversation_id, body.question, body.stream)


@router.post(
    "/{org_id}/conversations/{conversation_id}/messages/{message_id}/regenerate",
    response_model=MessageOut,
)
async def regenerate(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    conversation_id: UUID,
    message_id: UUID,
    stream: bool = False,
) -> Any:
    async with org_transaction(request, user, org_id) as ctx:
        await _own_conversation(ctx, user.id, conversation_id)
        target = await ctx.session.scalar(
            select(Message).where(
                Message.org_id == org_id,
                Message.conversation_id == conversation_id,
                Message.id == message_id,
                Message.role == "assistant",
            )
        )
        if target is None:
            raise not_found("message")
        question = await ctx.session.scalar(
            select(Message.content)
            .where(
                Message.org_id == org_id,
                Message.conversation_id == conversation_id,
                Message.role == "user",
                Message.created_at <= target.created_at,
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(1)
        )
        if question is None:
            raise not_found("message")
    return await _ask(
        request, user, org_id, conversation_id, question, stream, reuse_question=message_id
    )


@router.post("/{org_id}/conversations/{conversation_id}/messages/{message_id}/stop")
async def stop(
    request: Request, user: Authenticated, org_id: UUID, conversation_id: UUID, message_id: UUID
) -> MessageOut:
    """Stop an in-flight answer. A stopped message never receives an answer or citations."""
    async with org_transaction(request, user, org_id) as ctx:
        await _own_conversation(ctx, user.id, conversation_id)
        await ctx.session.execute(
            update(Message)
            .where(
                Message.org_id == org_id,
                Message.conversation_id == conversation_id,
                Message.id == message_id,
                Message.role == "assistant",
                Message.status == "streaming",
            )
            .values(status="stopped", content="Stopped.")
        )
        msg = await ctx.session.scalar(
            select(Message).where(
                Message.org_id == org_id,
                Message.conversation_id == conversation_id,
                Message.id == message_id,
            )
        )
        if msg is None:
            raise not_found("message")
        await ctx.session.refresh(msg)
        [out] = await _render(ctx, user.id, [msg])
        return out


@router.put(
    "/{org_id}/conversations/{conversation_id}/messages/{message_id}/feedback", status_code=204
)
async def give_feedback(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    conversation_id: UUID,
    message_id: UUID,
    body: FeedbackIn,
) -> Response:
    async with org_transaction(request, user, org_id) as ctx:
        await _own_conversation(ctx, user.id, conversation_id)
        exists = await ctx.session.scalar(
            select(Message.id).where(
                Message.org_id == org_id,
                Message.conversation_id == conversation_id,
                Message.id == message_id,
                Message.role == "assistant",
            )
        )
        if exists is None:
            raise not_found("message")
        stmt = insert(Feedback).values(
            id=uuid7(),
            org_id=org_id,
            message_id=message_id,
            user_id=user.id,
            rating=body.rating,
            category=body.category,
            comment=body.comment,
        )
        await ctx.session.execute(
            stmt.on_conflict_do_update(
                constraint="feedback_message_user_key",
                set_={
                    "rating": stmt.excluded.rating,
                    "category": stmt.excluded.category,
                    "comment": stmt.excluded.comment,
                    "created_at": func.now(),
                },
            )
        )
    return Response(status_code=204)


# --- source viewer -------------------------------------------------------------------


@router.get(
    "/{org_id}/conversations/{conversation_id}/messages/{message_id}/citations/{citation_id}/source"
)
async def open_source(
    request: Request,
    user: Authenticated,
    org_id: UUID,
    conversation_id: UUID,
    message_id: UUID,
    citation_id: UUID,
) -> SourceOut:
    """Open a citation. Permissions are re-validated now, not when the answer was written."""
    async with org_transaction(request, user, org_id) as ctx:
        await _own_conversation(ctx, user.id, conversation_id)
        cite = await ctx.session.scalar(
            select(MessageCitation)
            .join(
                Message,
                and_(
                    Message.org_id == MessageCitation.org_id,
                    Message.id == MessageCitation.message_id,
                ),
            )
            .where(
                MessageCitation.org_id == org_id,
                MessageCitation.id == citation_id,
                MessageCitation.message_id == message_id,
                Message.conversation_id == conversation_id,
            )
        )
        if cite is None:
            raise not_found("source")
        allowed = await authorized_among(ctx.session, user.id, org_id, [cite.version_id])
        if cite.version_id not in set(allowed):
            raise not_found("source")
        row = (
            await ctx.session.execute(
                select(Chunk, Document.title, DocumentVersion.version_no)
                .join(DocumentVersion, DocumentVersion.id == Chunk.version_id)
                .join(Document, Document.id == Chunk.document_id)
                .where(Chunk.org_id == org_id, Chunk.id == cite.chunk_id)
            )
        ).first()
        if row is None:
            raise not_found("source")
        chunk, title, version_no = row
        await audit.record(
            ctx.session,
            actor_user_id=user.id,
            org_id=org_id,
            action="source.opened",
            target_type="document",
            target_id=cite.document_id,
            metadata={"message_id": message_id, "version_no": version_no},
        )
        return SourceOut(
            citation_id=cite.id,
            document_id=cite.document_id,
            document_title=title,
            version_id=cite.version_id,
            version_no=version_no,
            section_path=list(chunk.section_path),
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            text=chunk.text,
            quote_start=cite.quote_start,
            quote_end=cite.quote_end,
        )
