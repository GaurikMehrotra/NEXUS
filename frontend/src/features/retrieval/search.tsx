"use client";

import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";
import { errorMessage } from "@/lib/api/client";

import { useCurrentOrg } from "../orgs/org-provider";
import { useDiscover } from "../insights/api";
import { STRATEGIES, useSearch } from "./api";

export function SearchPage() {
  const org = useCurrentOrg();
  const search = useSearch(org.id);
  const [query, setQuery] = useState("");
  const [strategy, setStrategy] = useState<(typeof STRATEGIES)[number]>("bm25");

  function submit(event: FormEvent) {
    event.preventDefault();
    if (query.trim()) search.mutate({ query: query.trim(), strategy });
  }

  const data = search.data;
  const related = useDiscover(org.id, search.variables?.query ?? "");
  return (
    <>
      <PageHeader
        title="Search"
        description="Find passages in the documents you are allowed to read. Keyword (BM25) search works without a model; vector and hybrid strategies need an embedding model."
      />
      <form onSubmit={submit} role="search" className="mb-4 flex flex-wrap gap-2">
        <Input
          type="search"
          aria-label="Search query"
          className="min-w-64 flex-1"
          maxLength={1000}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <Select aria-label="Strategy" value={strategy} onChange={(e) => setStrategy(e.target.value as typeof strategy)}>
          {STRATEGIES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </Select>
        <Button type="submit" disabled={search.isPending || !query.trim()}>
          Search
        </Button>
      </form>
      {search.error ? <Alert tone="danger">{errorMessage(search.error)}</Alert> : null}
      {data?.degraded ? (
        <Alert tone="warning" data-testid="search-degraded">
          {data.degraded.reason === "index_incomplete"
            ? `Semantic search is not ready: ${data.degraded.versions_without_vectors ?? "some"} readable document version(s) are not yet indexed by the configured model.`
            : "Semantic search is temporarily unavailable."}{" "}
          Showing keyword results instead of “{data.degraded.requested}”.
        </Alert>
      ) : null}
      {data && data.passages.length === 0 ? <p data-testid="no-results">No readable passages match.</p> : null}
      <ol className="flex flex-col gap-3" data-testid="results">
        {data?.passages.map((p) => (
          <li key={p.chunk_id} className="rounded-lg border bg-surface p-4">
            <div className="mb-1 flex flex-wrap items-center gap-2 text-sm">
              <span className="font-medium">{p.document_title}</span>
              {p.section_path.length ? (
                <span className="text-muted-foreground">{p.section_path.join(" › ")}</span>
              ) : null}
              {p.page_start != null ? <Badge>p. {p.page_start}</Badge> : null}
              <Badge tone="neutral">score {p.score.toFixed(3)}</Badge>
            </div>
            <p className="whitespace-pre-wrap text-sm">{p.text}</p>
          </li>
        ))}
      </ol>
      {related.data && related.data.items.length > 0 ? (
        <section aria-label="Related documents" className="mt-4" data-testid="related">
          <h2 className="text-sm font-medium">
            Related documents{" "}
            <Badge tone="neutral">{related.data.semantic ? "semantic" : "keyword match"}</Badge>
          </h2>
          <ul className="mt-1 text-sm">
            {related.data.items.slice(0, 5).map((d) => (
              <li key={d.document_id}>{d.title}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {data ? (
        <p className="mt-3 text-xs text-muted-foreground">
          Trace {data.trace_id} · {String(data.stats.latency_ms ?? "?")} ms
        </p>
      ) : null}
    </>
  );
}
