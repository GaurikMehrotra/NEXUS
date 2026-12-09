"use client";

import {
  AlertTriangle,
  CheckCircle2,
  CircleSlash,
  Database,
  HardDrive,
  Layers,
  RefreshCw,
  ServerCrash,
  type LucideIcon,
} from "lucide-react";
import { motion } from "motion/react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiResponseError, ApiUnreachableError, type DependencyStatus } from "@/lib/api/client";
import { env } from "@/lib/env";
import { cn } from "@/lib/utils";

import { READINESS_REFRESH_MS, useMeta, useReadiness, type ReadinessResult } from "./api";
import {
  CAPABILITIES,
  describeDependency,
  ERROR_EXPLANATIONS,
  orderedChecks,
} from "./presentation";

const ICONS: Record<string, LucideIcon> = {
  database: Database,
  vector_store: Layers,
  object_storage: HardDrive,
};

const timeFormat = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });

function fadeIn(index: number) {
  return {
    initial: { opacity: 0, y: 4 },
    animate: { opacity: 1, y: 0 },
    transition: { duration: 0.2, delay: index * 0.04 },
  };
}

export function SystemStatus() {
  const readiness = useReadiness();
  const meta = useMeta();

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="text-2xl font-semibold tracking-tight">System status</h1>
          <p className="text-sm text-muted-foreground">
            Live readiness of the NEXUS API and its dependencies, checked every{" "}
            {READINESS_REFRESH_MS / 1000} seconds.
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void readiness.refetch()}
          disabled={readiness.isFetching}
          data-testid="refresh-status"
        >
          <RefreshCw className={cn(readiness.isFetching && "animate-spin")} aria-hidden="true" />
          {readiness.isFetching ? "Checking…" : "Check now"}
        </Button>
      </div>

      <OverallStatus
        isPending={readiness.isPending}
        data={readiness.data}
        error={readiness.error}
      />

      <section aria-labelledby="dependencies-heading" className="flex flex-col gap-3">
        <h2 id="dependencies-heading" className="text-sm font-semibold">
          Dependencies
        </h2>
        <div className="grid gap-3 md:grid-cols-3">
          {readiness.isPending ? (
            [0, 1, 2].map((i) => <DependencySkeleton key={i} />)
          ) : readiness.data ? (
            orderedChecks(readiness.data.report.checks).map(([key, status], index) => (
              <motion.div key={key} {...fadeIn(index)}>
                <DependencyCard dependencyKey={key} status={status} />
              </motion.div>
            ))
          ) : (
            <Card className="md:col-span-3">
              <CardContent className="text-sm text-muted-foreground">
                Dependency status is unknown while the API cannot be reached.
              </CardContent>
            </Card>
          )}
        </div>
      </section>

      <div className="grid gap-3 md:grid-cols-2">
        <BuildCard meta={meta} />
        <CapabilitiesCard meta={meta} />
      </div>
    </div>
  );
}

function OverallStatus({
  isPending,
  data,
  error,
}: {
  isPending: boolean;
  data: ReadinessResult | undefined;
  error: Error | null;
}) {
  if (isPending) {
    return (
      <Card aria-busy="true" aria-label="Checking system status">
        <CardContent className="flex items-center gap-4">
          <Skeleton className="size-10 rounded-full" />
          <div className="flex flex-1 flex-col gap-2">
            <Skeleton className="h-4 w-48" />
            <Skeleton className="h-3 w-72 max-w-full" />
          </div>
        </CardContent>
      </Card>
    );
  }

  let tone: "success" | "warning" | "danger";
  let Icon: LucideIcon;
  let title: string;
  let detail: string;

  if (data && !error) {
    const checks = Object.values(data.report.checks);
    const down = checks.filter((check) => check.status === "down").length;
    if (data.report.status === "ready") {
      tone = "success";
      Icon = CheckCircle2;
      title = "All systems operational";
      detail = `The API and all ${checks.length} dependencies are responding.`;
    } else {
      tone = down === checks.length ? "danger" : "warning";
      Icon = AlertTriangle;
      title = down === checks.length ? "All dependencies unavailable" : "Degraded";
      detail = `${down} of ${checks.length} dependencies ${down === 1 ? "is" : "are"} unavailable. Features that rely on ${down === 1 ? "it" : "them"} will not work until ${down === 1 ? "it recovers" : "they recover"}.`;
    }
  } else if (error instanceof ApiResponseError) {
    tone = "danger";
    Icon = ServerCrash;
    title = "Unexpected response from the API";
    detail = `The API answered with HTTP ${error.status}.${error.requestId ? ` Request ID: ${error.requestId}.` : ""}`;
  } else {
    tone = "danger";
    Icon = ServerCrash;
    title = "API unreachable";
    detail = `The browser could not reach ${env.NEXT_PUBLIC_API_BASE_URL}. If the backend runs on a free hosting tier it may be waking up, which can take up to a minute.`;
    if (error && !(error instanceof ApiUnreachableError)) {
      detail = "The status check failed before the API could answer.";
    }
  }

  const toneClasses = {
    success: "bg-success-soft text-success",
    warning: "bg-warning-soft text-warning",
    danger: "bg-danger-soft text-danger",
  }[tone];

  return (
    <motion.div {...fadeIn(0)}>
      <Card role="status" aria-live="polite" data-testid="overall-status" data-tone={tone}>
        <CardContent className="flex flex-wrap items-center gap-4">
          <span className={cn("flex size-10 items-center justify-center rounded-full", toneClasses)}>
            <Icon className="size-5" aria-hidden="true" />
          </span>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <p className="font-semibold">{title}</p>
            <p className="text-sm text-muted-foreground">{detail}</p>
          </div>
          {data && (
            <p className="basis-full pl-14 text-xs text-muted-foreground tabular-nums sm:basis-auto sm:pl-0 sm:text-right">
              Last checked {timeFormat.format(data.checkedAt)}
              {data.requestId && (
                <>
                  <br />
                  <span className="font-mono">req {data.requestId.slice(0, 12)}</span>
                </>
              )}
            </p>
          )}
        </CardContent>
      </Card>
    </motion.div>
  );
}

function DependencyCard({
  dependencyKey,
  status,
}: {
  dependencyKey: string;
  status: DependencyStatus;
}) {
  const { name, description } = describeDependency(dependencyKey);
  const Icon = ICONS[dependencyKey] ?? Layers;
  const up = status.status === "up";
  return (
    <Card className="h-full" data-testid={`dependency-${dependencyKey}`} data-status={status.status}>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <Icon className="size-4 text-muted-foreground" aria-hidden="true" />
          <CardTitle>{name}</CardTitle>
        </div>
        <Badge tone={up ? "success" : "danger"}>
          <span
            className={cn("size-1.5 rounded-full", up ? "bg-success" : "bg-danger")}
            aria-hidden="true"
          />
          {up ? "Operational" : "Unavailable"}
        </Badge>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <CardDescription>{description}</CardDescription>
        {!up && status.error && (
          <p className="text-sm text-danger">{ERROR_EXPLANATIONS[status.error]}</p>
        )}
        <p className="text-xs text-muted-foreground tabular-nums">
          Response time {Math.round(status.latency_ms)} ms
        </p>
      </CardContent>
    </Card>
  );
}

function DependencySkeleton() {
  return (
    <Card>
      <CardContent className="flex flex-col gap-3">
        <div className="flex justify-between">
          <Skeleton className="h-4 w-24" />
          <Skeleton className="h-4 w-20 rounded-full" />
        </div>
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-2/3" />
      </CardContent>
    </Card>
  );
}

type MetaQuery = ReturnType<typeof useMeta>;

function BuildCard({ meta }: { meta: MetaQuery }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Build</CardTitle>
        <CardDescription>The API version currently answering requests.</CardDescription>
      </CardHeader>
      <CardContent>
        {meta.isPending ? (
          <div className="flex flex-col gap-2">
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-4 w-56" />
          </div>
        ) : meta.data ? (
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
            <dt className="text-muted-foreground">Version</dt>
            <dd className="font-mono" data-testid="build-version">
              {meta.data.version}
            </dd>
            <dt className="text-muted-foreground">Commit</dt>
            <dd className="font-mono">{meta.data.git_sha.slice(0, 12)}</dd>
            <dt className="text-muted-foreground">Environment</dt>
            <dd>
              <Badge tone={meta.data.environment === "production" ? "accent" : "neutral"}>
                {meta.data.environment}
              </Badge>
            </dd>
          </dl>
        ) : (
          <p className="text-sm text-muted-foreground">Build information is unavailable.</p>
        )}
      </CardContent>
    </Card>
  );
}

function CapabilitiesCard({ meta }: { meta: MetaQuery }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Capabilities</CardTitle>
        <CardDescription>What this deployment can do today, as reported by the API.</CardDescription>
      </CardHeader>
      <CardContent>
        {meta.isPending ? (
          <div className="flex flex-col gap-2">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-4 w-full" />
            ))}
          </div>
        ) : meta.data ? (
          <ul className="flex flex-col gap-2 text-sm" data-testid="capabilities">
            {CAPABILITIES.map(({ key, label, phase }) => {
              const available = meta.data.features[key];
              return (
                <li key={key} className="flex items-center justify-between gap-3">
                  <span className={cn(!available && "text-muted-foreground")}>{label}</span>
                  {available ? (
                    <Badge tone="success">Available</Badge>
                  ) : (
                    <Badge>
                      <CircleSlash aria-hidden="true" />
                      <span className="sr-only sm:not-sr-only">Not available yet · </span>
                      Phase {phase}
                    </Badge>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">Capabilities are unavailable.</p>
        )}
      </CardContent>
    </Card>
  );
}
