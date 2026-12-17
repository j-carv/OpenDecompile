import { useState } from "react";
import { CheckCircle2, XCircle } from "lucide-react";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { BreakdownRow, MatrixCell, OverviewData } from "@/lib/api";
import { cn, formatNumber, formatRelativeTime } from "@/lib/utils";

export interface SampleFilterPatch {
  lang?: string;
  arch?: string;
  opt_level?: string;
}

interface OverviewViewProps {
  data: OverviewData | null;
  loading: boolean;
  error: string | null;
  onOpenSample: (jobKey: string) => void;
  onOpenFailure: (jobKey: string) => void;
  onSelectStage: (stage: string) => void;
  onFilterSamples: (filter: SampleFilterPatch) => void;
}

type BreakdownTab = "lang" | "arch" | "opt" | "matrix" | "stage";

const PIPELINE_STAGES = ["generate", "compile", "ghidra", "reconstruct", "fuzz"] as const;

function StageSteps({ stage }: { stage: string | null }) {
  const idx = stage ? PIPELINE_STAGES.indexOf(stage as (typeof PIPELINE_STAGES)[number]) : -1;
  return (
    <div className="flex items-center gap-2">
      <div className="hidden items-center gap-1 sm:flex" aria-hidden="true">
        {PIPELINE_STAGES.map((name, i) => (
          <span
            key={name}
            className={
              i <= idx
                ? "h-1 w-3.5 rounded-full bg-primary"
                : "h-1 w-3.5 rounded-full bg-border-strong/70"
            }
          />
        ))}
      </div>
      <span className="w-[84px] font-mono text-[11px] text-foreground">{stage ?? "starting"}</span>
    </div>
  );
}

function BreakdownList({
  rows,
  onSelect,
}: {
  rows: BreakdownRow[];
  onSelect?: (name: string) => void;
}) {
  const maxTotal = Math.max(1, ...rows.map((r) => r.verified + r.failed));
  if (rows.length === 0) {
    return <p className="px-4 py-6 text-xs text-muted-foreground">No records yet.</p>;
  }
  return (
    <div className="divide-y divide-border">
      {rows.map((row) => {
        const total = row.verified + row.failed;
        const pct = total > 0 ? Math.round((row.verified / total) * 100) : 0;
        return (
          <button
            key={row.name}
            type="button"
            onClick={() => onSelect?.(row.name)}
            className="grid w-full grid-cols-[72px_1fr_92px_40px] items-center gap-3 px-4 py-2 text-left text-xs transition-colors duration-100 hover:bg-surface-hover cursor-pointer"
          >
            <span className="truncate font-mono text-foreground">{row.name}</span>
            <div className="flex h-1 w-full overflow-hidden rounded-full bg-surface">
              <div
                className="h-full bg-primary"
                style={{ width: `${(row.verified / maxTotal) * 100}%` }}
                aria-hidden="true"
              />
              <div
                className="h-full bg-border-strong"
                style={{ width: `${(row.failed / maxTotal) * 100}%` }}
                aria-hidden="true"
              />
            </div>
            <span className="text-right font-mono text-[11px] tabular-nums text-muted-foreground">
              <span className="text-foreground">{formatNumber(row.verified)}</span> /{" "}
              {formatNumber(total)}
            </span>
            <span className="text-right font-mono text-[11px] tabular-nums text-subtle-foreground">
              {pct}%
            </span>
          </button>
        );
      })}
    </div>
  );
}

function MatrixTable({
  cells,
  axis,
  onAxisChange,
  onPick,
}: {
  cells: MatrixCell[];
  axis: "opt" | "arch";
  onAxisChange: (axis: "opt" | "arch") => void;
  onPick: (lang: string, bucket: string) => void;
}) {
  const langs = Array.from(new Set(cells.map((c) => c.lang))).sort();
  const buckets = Array.from(new Set(cells.map((c) => c.bucket))).sort();
  const lookup = new Map(cells.map((c) => [`${c.lang}\0${c.bucket}`, c]));

  return (
    <div>
      <div className="flex items-center justify-between border-b border-border px-4 py-1.5 text-[11px] text-subtle-foreground">
        <span>Pass rate by language</span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => onAxisChange("opt")}
            className={cn(
              "rounded px-1.5 py-0.5 font-mono transition-colors cursor-pointer",
              axis === "opt" ? "bg-selection text-foreground" : "hover:text-foreground"
            )}
          >
            × opt
          </button>
          <button
            type="button"
            onClick={() => onAxisChange("arch")}
            className={cn(
              "rounded px-1.5 py-0.5 font-mono transition-colors cursor-pointer",
              axis === "arch" ? "bg-selection text-foreground" : "hover:text-foreground"
            )}
          >
            × arch
          </button>
        </div>
      </div>
      {langs.length === 0 ? (
        <p className="px-4 py-6 text-xs text-muted-foreground">No matrix data yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left font-mono text-[11px]">
            <thead>
              <tr className="border-b border-border text-subtle-foreground">
                <th className="py-1.5 pl-4 pr-2 font-medium">lang</th>
                {buckets.map((b) => (
                  <th key={b} className="px-2 py-1.5 text-right font-medium">
                    {b}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {langs.map((lang) => (
                <tr key={lang}>
                  <td className="py-1.5 pl-4 pr-2 text-foreground">{lang}</td>
                  {buckets.map((b) => {
                    const cell = lookup.get(`${lang}\0${b}`);
                    if (!cell) {
                      return (
                        <td key={b} className="px-2 py-1.5 text-right text-subtle-foreground">
                          —
                        </td>
                      );
                    }
                    const total = cell.verified + cell.failed;
                    const pct = total > 0 ? Math.round((cell.verified / total) * 100) : 0;
                    const tint =
                      pct >= 75
                        ? "bg-success-soft text-success"
                        : pct >= 40
                          ? "bg-warning-soft text-warning"
                          : "bg-destructive-soft text-destructive";
                    return (
                      <td key={b} className="p-1 text-right">
                        <button
                          type="button"
                          onClick={() => onPick(lang, b)}
                          title={`${lang} ${b}: ${cell.verified}/${total} verified`}
                          className={cn(
                            "w-full rounded px-1.5 py-0.5 text-right tabular-nums transition-opacity hover:opacity-85 cursor-pointer",
                            tint
                          )}
                        >
                          {pct}%
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function StageList({
  stages,
  onSelectStage,
}: {
  stages: Record<string, number>;
  onSelectStage: (stage: string) => void;
}) {
  const entries = Object.entries(stages).sort((a, b) => b[1] - a[1]);
  const totalFailed = entries.reduce((sum, [, count]) => sum + count, 0);
  const maxVal = Math.max(1, ...entries.map(([, count]) => count));

  if (totalFailed === 0) {
    return <p className="px-4 py-6 text-xs text-muted-foreground">No failures recorded.</p>;
  }

  return (
    <div className="divide-y divide-border">
      {entries.map(([stage, count]) => (
        <button
          key={stage}
          type="button"
          disabled={count === 0}
          onClick={() => onSelectStage(stage)}
          className="grid w-full grid-cols-[96px_1fr_48px] items-center gap-3 px-4 py-2 text-left text-xs transition-colors duration-150 hover:bg-surface-hover disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent cursor-pointer"
        >
          <span className="truncate font-mono text-foreground">{stage}</span>
          <div className="h-1 w-full overflow-hidden rounded-full bg-surface">
            <div
              className="h-full bg-destructive/75"
              style={{ width: `${(count / maxVal) * 100}%` }}
              aria-hidden="true"
            />
          </div>
          <span className="text-right font-mono text-[11px] tabular-nums text-muted-foreground">
            {formatNumber(count)}
          </span>
        </button>
      ))}
    </div>
  );
}

export function OverviewView({
  data,
  loading,
  error,
  onOpenSample,
  onOpenFailure,
  onSelectStage,
  onFilterSamples,
}: OverviewViewProps) {
  const [tab, setTab] = useState<BreakdownTab>("lang");
  const [matrixAxis, setMatrixAxis] = useState<"opt" | "arch">("opt");

  if (loading && !data) {
    return (
      <div className="flex h-full min-h-0 flex-1 flex-col gap-1.5">
        <div className="island flex h-10 shrink-0 items-center gap-4 px-4">
          <Skeleton className="h-3.5 w-24" />
          <Skeleton className="h-3.5 w-20" />
          <Skeleton className="h-3.5 w-28" />
        </div>
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-1.5 xl:grid-cols-[360px_1fr]">
          <div className="island p-4 space-y-2.5">
            {Array.from({ length: 6 }).map((_, i) => (
              <Skeleton key={i} className="h-6 w-full" />
            ))}
          </div>
          <div className="island p-4 space-y-2.5">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-7 w-full" />
            ))}
          </div>
        </div>
      </div>
    );
  }

  if (!data || !data.db_exists) {
    return (
      <section className="island flex h-full min-h-0 flex-1 flex-col overflow-hidden">
        {error && (
          <div className="border-b border-destructive/25 bg-destructive-soft px-4 py-2 text-xs text-destructive">
            Unable to reach the UI API: {error}
          </div>
        )}
        <EmptyState
          title="Waiting for checkpoint database"
          description={`No checkpoints.sqlite3 found in ${data?.output_dir ?? "output"}. Start the pipeline to stream live progress here.`}
          command="docker compose run --rm pipeline --config configs/smoke.toml"
        />
      </section>
    );
  }

  if (data.total === 0 && data.running === 0) {
    return (
      <section className="island flex h-full min-h-0 flex-1 flex-col overflow-hidden">
        <EmptyState
          title="No completed jobs yet"
          description="The checkpoint database exists, but no samples have started yet."
        />
      </section>
    );
  }

  const verifiedPct = data.total > 0 ? Math.round((data.verified / data.total) * 100) : 0;
  const activeStages = Object.entries(data.stages).filter(([, c]) => c > 0);
  const activeRuns = data.active ?? [];

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col gap-1.5">
      {error && (
        <div className="island shrink-0 border-destructive/30 bg-destructive-soft px-4 py-2 text-xs text-destructive">
          Unable to reach the UI API: {error}
        </div>
      )}

      {/* Compact single-line telemetry strip */}
      <div className="island flex min-h-10 shrink-0 flex-wrap items-center justify-between gap-x-5 gap-y-1.5 px-4 py-2 text-xs">
        <h1 className="sr-only">Overview</h1>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums">
          {data.running > 0 && (
            <>
              <div className="flex items-baseline gap-1.5">
                <span className="font-mono text-[13px] font-medium text-primary">
                  {formatNumber(data.running)}
                </span>
                <span className="text-foreground">running</span>
              </div>
              <span className="h-3 w-px bg-border" aria-hidden="true" />
            </>
          )}
          <div className="flex items-baseline gap-1.5">
            <span className="font-mono text-[13px] font-medium text-foreground">
              {formatNumber(data.verified)}
            </span>
            <span className="text-muted-foreground">verified</span>
            {data.total > 0 && (
              <span className="font-mono text-[11px] text-success">{verifiedPct}%</span>
            )}
          </div>
          <span className="h-3 w-px bg-border" aria-hidden="true" />
          <div className="flex items-baseline gap-1.5">
            <span className="font-mono text-[13px] font-medium text-foreground">
              {formatNumber(data.failed)}
            </span>
            <span className="text-muted-foreground">failed</span>
          </div>
          <span className="h-3 w-px bg-border" aria-hidden="true" />
          <div className="flex items-baseline gap-1.5">
            <span className="font-mono text-[13px] font-medium text-foreground">
              {data.fuzz_pass_rate !== null ? `${data.fuzz_pass_rate.toFixed(1)}%` : "—"}
            </span>
            <span className="text-muted-foreground">fuzz pass</span>
          </div>
          <span className="hidden h-3 w-px bg-border sm:inline-block" aria-hidden="true" />
          <div className="hidden items-baseline gap-1.5 sm:flex">
            <span className="font-mono text-[13px] font-medium text-foreground">
              {formatNumber(data.cached_sources)}
            </span>
            <span className="text-muted-foreground">cached</span>
          </div>
          {data.throughput_per_min !== null && data.throughput_per_min > 0 && (
            <>
              <span className="hidden h-3 w-px bg-border md:inline-block" aria-hidden="true" />
              <div className="hidden items-baseline gap-1 md:flex">
                <span className="font-mono text-[13px] font-medium text-foreground">
                  {data.throughput_per_min.toFixed(1)}
                </span>
                <span className="text-muted-foreground">/min</span>
              </div>
            </>
          )}
        </div>

        <div className="flex items-center gap-3">
          {data.total > 0 && (
            <div
              className="hidden h-1.5 w-32 overflow-hidden rounded-full bg-surface md:flex"
              aria-label={`${verifiedPct}% verified`}
            >
              <div className="h-full bg-primary" style={{ width: `${verifiedPct}%` }} />
              <div
                className="h-full bg-border-strong"
                style={{ width: `${100 - verifiedPct}%` }}
              />
            </div>
          )}
          {data.last_updated && (
            <span className="tabular-nums text-[11px] text-subtle-foreground">
              Updated {formatRelativeTime(data.last_updated)}
            </span>
          )}
        </div>
      </div>

      {/* Floating workbench islands */}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-1.5 xl:grid-cols-[380px_1fr]">
        {/* Left island: Distribution */}
        <section className="island flex min-h-0 flex-col overflow-hidden">
          <div className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-border px-4">
            <h2 className="text-xs font-semibold text-foreground">Distribution</h2>
            <Tabs value={tab} onValueChange={(v) => setTab(v as BreakdownTab)} className="h-full">
              <TabsList className="gap-2.5">
                <TabsTrigger value="lang">Lang</TabsTrigger>
                <TabsTrigger value="arch">Arch</TabsTrigger>
                <TabsTrigger value="opt">Opt</TabsTrigger>
                <TabsTrigger value="matrix">Matrix</TabsTrigger>
                <TabsTrigger value="stage">
                  Fail{activeStages.length > 0 ? ` (${formatNumber(data.failed)})` : ""}
                </TabsTrigger>
              </TabsList>
            </Tabs>
          </div>
          <div className="code-scroll min-h-0 flex-1 overflow-y-auto">
            {tab === "lang" && (
              <BreakdownList rows={data.by_lang} onSelect={(lang) => onFilterSamples({ lang })} />
            )}
            {tab === "arch" && (
              <BreakdownList rows={data.by_arch} onSelect={(arch) => onFilterSamples({ arch })} />
            )}
            {tab === "opt" && (
              <BreakdownList
                rows={data.by_opt}
                onSelect={(opt_level) => onFilterSamples({ opt_level })}
              />
            )}
            {tab === "matrix" && (
              <MatrixTable
                cells={matrixAxis === "opt" ? data.matrix_lang_opt : data.matrix_lang_arch}
                axis={matrixAxis}
                onAxisChange={setMatrixAxis}
                onPick={(lang, bucket) =>
                  onFilterSamples(
                    matrixAxis === "opt" ? { lang, opt_level: bucket } : { lang, arch: bucket }
                  )
                }
              />
            )}
            {tab === "stage" && <StageList stages={data.stages} onSelectStage={onSelectStage} />}
          </div>
          <div className="flex h-8 shrink-0 items-center justify-between border-t border-border px-4 font-mono text-[11px] text-subtle-foreground">
            <span className="truncate">{data.output_dir}/checkpoints.sqlite3</span>
            <span className="shrink-0 tabular-nums">{formatNumber(data.total)} done</span>
          </div>
        </section>

        {/* Right column: optional In flight island + Recent runs island */}
        <div className="flex min-h-0 min-w-0 flex-col gap-1.5">
          {activeRuns.length > 0 && (
            <section className="island flex max-h-[220px] shrink-0 flex-col overflow-hidden">
              <div className="flex h-9 shrink-0 items-center justify-between border-b border-border px-4">
                <div className="flex items-baseline gap-2">
                  <h2 className="text-xs font-semibold text-foreground">In flight</h2>
                  <span className="font-mono text-[11px] tabular-nums text-primary">
                    {formatNumber(data.running)}
                  </span>
                </div>
                <span className="text-[11px] text-subtle-foreground">
                  generate / compile / ghidra / reconstruct / fuzz
                </span>
              </div>
              <div className="code-scroll min-h-0 flex-1 overflow-auto divide-y divide-border">
                {activeRuns.map((run) => (
                  <div
                    key={run.job_key}
                    className="flex items-center justify-between gap-4 px-4 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="truncate font-mono text-foreground">{run.job_key}</div>
                      <div className="font-mono text-[11px] text-subtle-foreground">
                        {run.source_lang} / {run.arch} / {run.opt_level}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-4">
                      <StageSteps stage={run.current_stage} />
                      <span className="w-14 text-right font-mono text-[11px] tabular-nums text-subtle-foreground">
                        {formatRelativeTime(run.updated_at)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="island flex min-h-0 flex-1 flex-col overflow-hidden">
            <div className="flex h-10 shrink-0 items-center justify-between border-b border-border px-4">
              <h2 className="text-xs font-semibold text-foreground">Recent runs</h2>
              <span className="text-[11px] text-subtle-foreground">Select a row to inspect</span>
            </div>
            {data.recent.length === 0 ? (
              <p className="px-4 py-6 text-xs text-muted-foreground">
                Waiting for the first job to finish.
              </p>
            ) : (
              <div className="code-scroll min-h-0 flex-1 overflow-auto">
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="sticky top-0 z-10 bg-island text-[11px] font-medium text-subtle-foreground">
                    <tr className="border-b border-border">
                      <th className="py-2 pl-4 pr-2 font-medium">Job</th>
                      <th className="hidden px-2 py-2 font-medium sm:table-cell">Domain</th>
                      <th className="hidden px-2 py-2 font-medium md:table-cell">Target</th>
                      <th className="px-2 py-2 font-medium">Status</th>
                      <th className="py-2 pl-2 pr-4 text-right font-medium">When</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {data.recent.map((run) => {
                      const isVerified = run.status === "verified";
                      return (
                        <tr
                          key={run.job_key}
                          tabIndex={0}
                          role="button"
                          onClick={() =>
                            isVerified ? onOpenSample(run.job_key) : onOpenFailure(run.job_key)
                          }
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              if (isVerified) onOpenSample(run.job_key);
                              else onOpenFailure(run.job_key);
                            }
                          }}
                          className="transition-colors duration-100 hover:bg-surface-hover cursor-pointer"
                        >
                          <td className="max-w-[280px] py-2 pl-4 pr-2">
                            <div className="flex items-center gap-2">
                              {isVerified ? (
                                <CheckCircle2
                                  className="size-3.5 shrink-0 text-success"
                                  strokeWidth={1.75}
                                />
                              ) : (
                                <XCircle
                                  className="size-3.5 shrink-0 text-destructive"
                                  strokeWidth={1.75}
                                />
                              )}
                              <span className="truncate font-mono text-foreground">
                                {run.job_key}
                              </span>
                            </div>
                          </td>
                          <td className="hidden whitespace-nowrap px-2 py-2 text-muted-foreground sm:table-cell">
                            {run.domain}
                          </td>
                          <td className="hidden whitespace-nowrap px-2 py-2 font-mono text-[11px] text-muted-foreground md:table-cell">
                            {run.source_lang} / {run.arch} / {run.opt_level}
                          </td>
                          <td className="whitespace-nowrap px-2 py-2">
                            {isVerified ? (
                              <span className="text-success">verified</span>
                            ) : (
                              <Badge
                                variant={run.error_stage === "trivial" ? "warning" : "destructive"}
                              >
                                {run.error_stage ?? "failed"}
                              </Badge>
                            )}
                          </td>
                          <td className="whitespace-nowrap py-2 pl-2 pr-4 text-right font-mono text-[11px] tabular-nums text-subtle-foreground">
                            {formatRelativeTime(run.updated_at)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
