"use client";

import { RefreshCw, Square, ThumbsDown, ThumbsUp, Trash2 } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { errorMessage } from "@/lib/api/client";

import { downloadCsv } from "../insights/api";
import { useCurrentOrg } from "../orgs/org-provider";
import {
  askStreaming,
  useConversation,
  useConversations,
  useCreateConversation,
  useDeleteConversation,
  useFeedback,
  useRegenerate,
  useRenameConversation,
  useSource,
  useStop,
  type Message,
} from "./api";

import { useQueryClient } from "@tanstack/react-query";

export const EVIDENCE_ONLY_LABEL = "Evidence only — no AI-generated answer.";

type Passage = { marker: string; title: string; page_start: number | null; section_path: string[] };
type Statement = { text: string; kind: string; downgraded?: boolean; markers: string[] };
type Conflict = { summary: string; label: string; markers: string[] };
type Answer = {
  statements?: Statement[];
  conflicts?: Conflict[];
  follow_ups?: string[];
  passages?: Passage[];
  excerpts?: { marker: string; text: string }[];
};

export function AskPage() {
  const org = useCurrentOrg();
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [activeId, setActiveId] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState<{ question: string; messageId: string | null; stage: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);

  const conversations = useConversations(org.id, search);
  const detail = useConversation(org.id, activeId);
  const create = useCreateConversation(org.id);
  const rename = useRenameConversation(org.id);
  const remove = useDeleteConversation(org.id);
  const stop = useStop(org.id, activeId ?? "");

  async function ask(text: string) {
    setError(null);
    let id = activeId;
    if (!id) {
      // Title from the first question so the list is readable (and not all "New conversation").
      id = (await create.mutateAsync(text.slice(0, 80))).id;
      setActiveId(id);
    }
    const controller = new AbortController();
    abort.current = controller;
    setPending({ question: text, messageId: null, stage: "retrieving" });
    try {
      await askStreaming(
        org.id,
        id,
        text,
        {
          onMessageId: (m) => setPending((p) => (p ? { ...p, messageId: m } : p)),
          onStatus: (stage) => setPending((p) => (p ? { ...p, stage } : p)),
        },
        controller.signal,
      );
    } catch (e) {
      if (!controller.signal.aborted) setError(errorMessage(e));
    } finally {
      setPending(null);
      abort.current = null;
      await qc.invalidateQueries({ queryKey: ["org", org.id, "conversations"] });
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const text = question.trim();
    if (!text || pending) return;
    setQuestion("");
    void ask(text);
  }

  function onStop() {
    const messageId = pending?.messageId;
    abort.current?.abort();
    if (messageId) stop.mutate(messageId);
  }

  return (
    <>
      <PageHeader
        title="Ask"
        description="Answers use only documents you can read now, and every claim is checked against its source. If nothing reliable is found, NEXUS says so."
      />
      <div className="grid gap-4 md:grid-cols-[16rem_1fr]">
        <aside aria-label="Conversations" className="flex flex-col gap-2">
          <Button
            variant="outline"
            onClick={() => {
              setActiveId(null);
              setError(null);
            }}
          >
            New conversation
          </Button>
          <Input
            type="search"
            aria-label="Search conversations"
            placeholder="Search conversations"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {conversations.isLoading ? <Skeleton className="h-16" /> : null}
          {conversations.data?.items.length === 0 ? (
            <p className="text-sm text-muted-foreground">No conversations yet.</p>
          ) : null}
          <ul className="flex flex-col gap-1">
            {conversations.data?.items.map((c) => (
              <li key={c.id} className="flex items-center gap-1">
                <button
                  type="button"
                  aria-current={c.id === activeId}
                  onClick={() => setActiveId(c.id)}
                  className="min-w-0 flex-1 truncate rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted aria-[current=true]:bg-muted aria-[current=true]:font-medium"
                >
                  {c.title}
                </button>
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label={`Delete conversation ${c.title}`}
                  onClick={() => {
                    remove.mutate(c.id);
                    if (c.id === activeId) setActiveId(null);
                  }}
                >
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
        </aside>

        <section aria-label="Conversation" className="flex min-w-0 flex-col gap-3">
          {detail.data ? (
            <Button
              variant="outline"
              size="sm"
              className="self-end"
              onClick={() =>
                void downloadCsv(
                  `/api/v1/orgs/${org.id}/conversations/${detail.data.id}/export`,
                  "conversation.csv",
                ).catch((e) => setError(errorMessage(e)))
              }
            >
              Export CSV
            </Button>
          ) : null}
          {detail.data ? (
            <RenameTitle
              key={detail.data.id}
              title={detail.data.title}
              onSave={(title) => rename.mutate({ id: detail.data.id, title })}
            />
          ) : null}
          {detail.isLoading && activeId ? <Skeleton className="h-32" /> : null}
          {!activeId && !pending ? (
            <p className="text-sm text-muted-foreground" data-testid="empty-conversation">
              Ask a question about your organization&apos;s documents.
            </p>
          ) : null}
          {detail.data?.messages.map((m, i, all) => (
            <MessageView
              key={m.id}
              orgId={org.id}
              conversationId={detail.data.id}
              message={m}
              isLast={i === all.length - 1}
              busy={pending !== null}
              onFollowUp={(q) => void ask(q)}
            />
          ))}
          {pending ? (
            <div role="status" className="rounded-lg border bg-surface p-3 text-sm" data-testid="pending">
              <p className="mb-1 font-medium">{pending.question}</p>
              <p className="text-muted-foreground">
                {pending.stage === "validating"
                  ? "Checking every claim against its source…"
                  : "Searching your documents…"}
              </p>
              <Button size="sm" variant="outline" className="mt-2" onClick={onStop}>
                <Square /> Stop
              </Button>
            </div>
          ) : null}
          {error ? <Alert tone="danger">{error}</Alert> : null}
          <form onSubmit={submit} className="flex gap-2">
            <Input
              aria-label="Your question"
              className="flex-1"
              maxLength={2000}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              disabled={pending !== null}
            />
            <Button type="submit" disabled={pending !== null || !question.trim()}>
              Ask
            </Button>
          </form>
        </section>
      </div>
    </>
  );
}

function RenameTitle({ title, onSave }: { title: string; onSave: (title: string) => void }) {
  const [value, setValue] = useState(title);
  return (
    <Input
      aria-label="Conversation title"
      value={value}
      maxLength={200}
      onChange={(e) => setValue(e.target.value)}
      onBlur={() => value.trim() && value.trim() !== title && onSave(value.trim())}
    />
  );
}

function MessageView(props: {
  orgId: string;
  conversationId: string;
  message: Message;
  isLast: boolean;
  busy: boolean;
  onFollowUp: (q: string) => void;
}) {
  const { orgId, conversationId, message: m } = props;
  const [citationId, setCitationId] = useState<string | null>(null);
  const feedback = useFeedback(orgId, conversationId);
  const regenerate = useRegenerate(orgId, conversationId);

  if (m.role === "user") {
    return (
      <div className="self-end rounded-lg bg-muted px-3 py-2 text-sm" data-testid="user-message">
        {m.content}
      </div>
    );
  }
  const answer = (m.answer ?? {}) as Answer;
  const citationFor = (marker: string) => m.citations.find((c) => c.marker === marker);
  return (
    <article className="rounded-lg border bg-surface p-4" aria-label="Answer" data-testid="answer">
      {m.redacted ? (
        <Alert tone="warning">{m.content}</Alert>
      ) : m.answer_mode === "generated" ? (
        <>
          <ul className="flex flex-col gap-2">
            {answer.statements?.map((s, i) => (
              <li key={i} className="text-sm">
                {s.text} {s.kind === "inference" ? <Badge tone="warning">Inference</Badge> : null}{" "}
                {s.markers.map((marker) => {
                  const c = citationFor(marker);
                  return c ? (
                    <button
                      key={marker}
                      type="button"
                      className="rounded border px-1 text-xs text-primary hover:bg-muted"
                      aria-label={`Open source ${marker}`}
                      onClick={() => setCitationId(c.id)}
                    >
                      {marker}
                    </button>
                  ) : null;
                })}
              </li>
            ))}
          </ul>
          {answer.conflicts?.length ? (
            <div className="mt-3 flex flex-col gap-1" data-testid="conflicts">
              {answer.conflicts.map((c, i) => (
                <Alert key={i} tone="warning">
                  <Badge tone="warning">Conflict {c.label}</Badge> {c.summary} ({c.markers.join(", ")})
                </Alert>
              ))}
            </div>
          ) : null}
        </>
      ) : m.answer_mode === "evidence_only" ? (
        <>
          <Badge tone="accent">{EVIDENCE_ONLY_LABEL}</Badge>
          <ul className="mt-2 flex flex-col gap-2">
            {answer.excerpts?.map((e) => {
              const c = citationFor(e.marker);
              const p = answer.passages?.find((x) => x.marker === e.marker);
              return (
                <li key={e.marker} className="rounded border p-2 text-sm">
                  <button
                    type="button"
                    className="mb-1 font-medium text-primary"
                    onClick={() => c && setCitationId(c.id)}
                  >
                    {p?.title ?? e.marker}
                  </button>
                  <p className="line-clamp-4 text-muted-foreground">{e.text}</p>
                </li>
              );
            })}
          </ul>
        </>
      ) : (
        <Alert tone="info" data-testid="abstained">
          {m.content}
        </Alert>
      )}
      {answer.follow_ups?.length ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {answer.follow_ups.map((f) => (
            <Button key={f} size="sm" variant="outline" disabled={props.busy} onClick={() => props.onFollowUp(f)}>
              {f}
            </Button>
          ))}
        </div>
      ) : null}
      {m.status === "complete" && !m.redacted ? (
        <div className="mt-3 flex items-center gap-1 text-xs text-muted-foreground">
          <Button
            size="icon"
            variant="ghost"
            aria-label="Helpful"
            aria-pressed={m.feedback === "up"}
            onClick={() => feedback.mutate({ messageId: m.id, rating: "up" })}
          >
            <ThumbsUp />
          </Button>
          <Button
            size="icon"
            variant="ghost"
            aria-label="Not helpful"
            aria-pressed={m.feedback === "down"}
            onClick={() => feedback.mutate({ messageId: m.id, rating: "down", category: "incorrect" })}
          >
            <ThumbsDown />
          </Button>
          {props.isLast ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={props.busy || regenerate.isPending}
              onClick={() => regenerate.mutate(m.id)}
            >
              <RefreshCw /> Regenerate
            </Button>
          ) : null}
          {m.provider ? (
            <span>
              {m.input_tokens ?? 0}+{m.output_tokens ?? 0} tokens · {m.latency_ms ?? 0} ms
            </span>
          ) : null}
        </div>
      ) : null}
      {m.status === "stopped" ? <p className="mt-2 text-sm text-muted-foreground">Stopped.</p> : null}
      {citationId ? (
        <SourceSheet
          orgId={orgId}
          conversationId={conversationId}
          messageId={m.id}
          citationId={citationId}
          onClose={() => setCitationId(null)}
        />
      ) : null}
    </article>
  );
}

function SourceSheet(props: {
  orgId: string;
  conversationId: string;
  messageId: string;
  citationId: string;
  onClose: () => void;
}) {
  const source = useSource(props.orgId, props.conversationId, props.messageId, props.citationId);
  const s = source.data;
  return (
    <Sheet open onOpenChange={(open) => !open && props.onClose()}>
      <SheetContent className="left-auto right-0 w-[28rem] max-w-[95vw] border-l border-r-0 bg-surface p-4">
        <SheetTitle>{s?.document_title ?? "Source"}</SheetTitle>
        <SheetDescription>
          {s
            ? `Version ${s.version_no}${s.page_start ? ` · page ${s.page_start}` : ""}${
                s.section_path.length ? ` · ${s.section_path.join(" › ")}` : ""
              }`
            : "Checking that you can still read this source…"}
        </SheetDescription>
        {source.isLoading ? <Skeleton className="mt-4 h-32" /> : null}
        {source.error ? (
          <Alert tone="warning" className="mt-4">
            This source is no longer available to you.
          </Alert>
        ) : null}
        {s ? (
          <p className="mt-4 overflow-y-auto whitespace-pre-wrap text-sm" data-testid="source-text">
            {s.quote_start !== null && s.quote_end !== null ? (
              <>
                {s.text.slice(0, s.quote_start)}
                <mark>{s.text.slice(s.quote_start, s.quote_end)}</mark>
                {s.text.slice(s.quote_end)}
              </>
            ) : (
              s.text
            )}
          </p>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
