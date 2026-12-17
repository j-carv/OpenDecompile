import { useEffect, useState } from "react";
import { ArrowLeft, ChevronLeft, ChevronRight, Search, X } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  api,
  type FailureItem,
  type GroupedFailuresResponse,
  type PaginatedResponse,
} from "@/lib/api";
import { cn, formatNumber, formatRelativeTime } from "@/lib/utils";

interface FailuresViewProps {
  selectedJobKey: string | null;
  onSelectJobKey: (jobKey: string | null) => void;
  initialStage: string;
  onStageChange: (stage: string) => void;
  refreshTick: number;
}

const PAGE_SIZE = 40;

function stageVariant(stage: string | null): "destructive" | "warning" | "neutral" {
  if (stage === "trivial") return "warning";
  if (!stage) return "neutral";
  return "destructive";
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

export function FailuresView({
  selectedJobKey,
  onSelectJobKey,
  initialStage,
  onStageChange,
  refreshTick,
}: FailuresViewProps) {
  const [mode, setMode] = useState<"list" | "grouped">("list");
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [lang, setLang] = useState("");
  const [arch, setArch] = useState("");
  const [offset, setOffset] = useState(0);

  const [list, setList] = useState<PaginatedResponse<FailureItem> | null>(null);
  const [grouped, setGrouped] = useState<GroupedFailuresResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedSearch(search);
      setOffset(0);
    }, 200);
    return () => window.clearTimeout(t);
  }, [search]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading((prev) => (list === null ? true : prev));
    api
      .failures(
        {
          q: debouncedSearch,
          stage: initialStage,
          lang,
          arch,
          limit: PAGE_SIZE,
          offset,
        },
        controller.signal
      )
      .then((res) => {
        setList(res);
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load failures");
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedSearch, initialStage, lang, arch, offset, refreshTick]);

  useEffect(() => {
    if (mode !== "grouped") return;
    const controller = new AbortController();
    api
      .groupedFailures({ q: debouncedSearch, stage: initialStage, lang, arch }, controller.signal)
      .then((res) => setGrouped(res))
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to group failures");
      });
    return () => controller.abort();
  }, [mode, debouncedSearch, initialStage, lang, arch, refreshTick]);

  const items = list?.items ?? [];

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey || isTypingTarget(e.target)) return;
      if (e.key === "Escape" && selectedJobKey) {
        onSelectJobKey(null);
        return;
      }
      if (mode !== "list" || items.length === 0) return;
      if (e.key === "j" || e.key === "ArrowDown") {
        e.preventDefault();
        const idx = selectedJobKey ? items.findIndex((i) => i.job_key === selectedJobKey) : -1;
        const next = items[Math.min(items.length - 1, idx + 1)];
        if (next) onSelectJobKey(next.job_key);
      } else if (e.key === "k" || e.key === "ArrowUp") {
        e.preventDefault();
        const idx = selectedJobKey ? items.findIndex((i) => i.job_key === selectedJobKey) : items.length;
        const prev = items[Math.max(0, idx - 1)];
        if (prev) onSelectJobKey(prev.job_key);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [items, mode, selectedJobKey, onSelectJobKey]);

  const total = list?.total ?? 0;
  const selected = items.find((i) => i.job_key === selectedJobKey) ?? null;
  const hasFilters = Boolean(search || initialStage || lang || arch);
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(total, offset + items.length);

  function clearFilters() {
    setSearch("");
    setDebouncedSearch("");
    onStageChange("");
    setLang("");
    setArch("");
    setOffset(0);
  }

  return (
    <div className="flex h-full min-h-0 flex-1 gap-1.5">
      <section
        className={cn(
          "island flex min-h-0 flex-col overflow-hidden",
          selectedJobKey ? "hidden w-full shrink-0 lg:flex lg:w-[340px] xl:w-[360px]" : "flex-1"
        )}
      >
        <header className="flex h-10 shrink-0 items-center justify-between gap-2 border-b border-border px-3.5">
          <div className="flex items-baseline gap-2">
            <h1 className="text-xs font-semibold text-foreground">Failures</h1>
            {list?.db_exists && (
              <span className="font-mono text-[11px] tabular-nums text-subtle-foreground">
                {formatNumber(total)}
              </span>
            )}
          </div>
          <div className="flex items-center gap-1.5">
            {hasFilters && (
              <Button variant="ghost" size="sm" onClick={clearFilters} className="h-6 px-2 text-xs">
                Clear
              </Button>
            )}
            <div className="flex items-center rounded-md border border-border bg-surface p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setMode("list")}
                className={cn(
                  "rounded px-2 py-0.5 font-medium transition-colors cursor-pointer",
                  mode === "list"
                    ? "bg-island text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                List
              </button>
              <button
                type="button"
                onClick={() => setMode("grouped")}
                className={cn(
                  "rounded px-2 py-0.5 font-medium transition-colors cursor-pointer",
                  mode === "grouped"
                    ? "bg-island text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                Grouped
              </button>
            </div>
          </div>
        </header>

        <div
          className={cn(
            "shrink-0 border-b border-border p-3",
            selectedJobKey ? "space-y-2" : "flex flex-wrap items-center gap-2"
          )}
        >
          <div className={cn("relative", selectedJobKey ? "w-full" : "min-w-[200px] flex-1")}>
            <Search
              className="pointer-events-none absolute left-2.5 top-2 size-4 text-subtle-foreground"
              strokeWidth={1.75}
            />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search key, domain, or error"
              aria-label="Filter failures"
              className="pl-8"
            />
          </div>
          <div className={cn(selectedJobKey ? "grid grid-cols-3 gap-2" : "flex items-center gap-2")}>
            <NativeSelect
              aria-label="Stage"
              placeholder="All stages"
              value={initialStage}
              onChange={(e) => {
                onStageChange(e.target.value);
                setOffset(0);
              }}
            >
              {(list?.facets.error_stage ?? []).map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </NativeSelect>
            <NativeSelect
              aria-label="Language"
              placeholder="All langs"
              value={lang}
              onChange={(e) => {
                setLang(e.target.value);
                setOffset(0);
              }}
            >
              {(list?.facets.source_lang ?? []).map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </NativeSelect>
            <NativeSelect
              aria-label="Architecture"
              placeholder="All archs"
              value={arch}
              onChange={(e) => {
                setArch(e.target.value);
                setOffset(0);
              }}
            >
              {(list?.facets.arch ?? []).map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </NativeSelect>
          </div>
        </div>

        {error && (
          <div className="border-b border-destructive/25 bg-destructive-soft px-4 py-2 text-xs text-destructive">
            {error}
          </div>
        )}

        {loading && !list ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-14 w-full" />
            ))}
          </div>
        ) : !list?.db_exists ? (
          <EmptyState
            title="No failures recorded"
            description="Failed jobs and their stage diagnostics will appear here once the pipeline starts."
          />
        ) : mode === "grouped" ? (
          (grouped?.groups.length ?? 0) === 0 ? (
            <EmptyState
              title="No matching failure groups"
              description={hasFilters ? "Try clearing one or more filters." : "Zero failed jobs."}
            />
          ) : (
            <div className="code-scroll min-h-0 flex-1 overflow-y-auto divide-y divide-border">
              {(grouped?.groups ?? []).map((g) => (
                <button
                  key={`${g.stage}:${g.signature}`}
                  type="button"
                  onClick={() => {
                    onSelectJobKey(g.sample_job_key);
                  }}
                  className="block w-full px-3.5 py-2.5 text-left transition-colors duration-100 hover:bg-surface-hover cursor-pointer"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-medium tabular-nums text-primary">
                        {formatNumber(g.count)}×
                      </span>
                      <Badge variant={stageVariant(g.stage)}>{g.stage}</Badge>
                    </div>
                    <span className="font-mono text-[10px] tabular-nums text-subtle-foreground">
                      {formatRelativeTime(g.last_seen)}
                    </span>
                  </div>
                  <p className="mt-1 truncate font-mono text-xs text-foreground">{g.signature}</p>
                  <p className="mt-0.5 truncate font-mono text-[10px] text-subtle-foreground">
                    e.g. {g.sample_job_key}
                  </p>
                </button>
              ))}
            </div>
          )
        ) : items.length === 0 ? (
          <EmptyState
            title="No matching failures"
            description={hasFilters ? "Try clearing one or more filters." : "Zero failed jobs."}
          />
        ) : (
          <div className="code-scroll min-h-0 flex-1 overflow-y-auto divide-y divide-border">
            {items.map((item) => {
              const active = item.job_key === selectedJobKey;
              const firstLine = (item.error_message ?? "").split("\n")[0];
              return (
                <button
                  key={item.job_key}
                  type="button"
                  onClick={() => onSelectJobKey(item.job_key)}
                  className={cn(
                    "block w-full px-3.5 py-2 text-left transition-colors duration-100 cursor-pointer",
                    active ? "bg-selection" : "hover:bg-surface-hover"
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={cn(
                        "truncate font-mono text-xs",
                        active ? "font-medium text-foreground" : "text-secondary-foreground"
                      )}
                    >
                      {item.job_key}
                    </span>
                    <Badge variant={stageVariant(item.error_stage)}>
                      {item.error_stage ?? "unknown"}
                    </Badge>
                  </div>
                  {firstLine && (
                    <p className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground">
                      {firstLine}
                    </p>
                  )}
                  <div className="mt-0.5 flex items-center justify-between gap-2 font-mono text-[10px] text-subtle-foreground">
                    <span>
                      {item.source_lang} / {item.arch} / {item.opt_level}
                    </span>
                    <span className="tabular-nums">{formatRelativeTime(item.updated_at)}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {mode === "list" && total > PAGE_SIZE && (
          <footer className="flex h-9 shrink-0 items-center justify-between border-t border-border px-3 text-xs text-muted-foreground">
            <span className="font-mono text-[11px] tabular-nums">
              {formatNumber(start)}–{formatNumber(end)} of {formatNumber(total)}
            </span>
            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="icon"
                disabled={offset === 0}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                aria-label="Previous page"
              >
                <ChevronLeft className="size-3.5" strokeWidth={1.75} />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                aria-label="Next page"
              >
                <ChevronRight className="size-3.5" strokeWidth={1.75} />
              </Button>
            </div>
          </footer>
        )}
      </section>

      {selectedJobKey && (
        <section className="island flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <header className="flex h-10 shrink-0 items-center justify-between gap-3 border-b border-border px-3.5">
            <div className="flex min-w-0 items-center gap-2">
              <Button
                variant="ghost"
                size="icon"
                onClick={() => onSelectJobKey(null)}
                className="lg:hidden"
                aria-label="Back to failures"
              >
                <ArrowLeft className="size-3.5" strokeWidth={1.75} />
              </Button>
              <h2 className="truncate font-mono text-xs font-medium text-foreground">
                {selectedJobKey}
              </h2>
            </div>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => onSelectJobKey(null)}
              aria-label="Close inspector"
            >
              <X className="size-3.5" strokeWidth={1.75} />
            </Button>
          </header>

          {selected ? (
            <>
              <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-surface/40 px-3.5 py-1.5 text-[11px] text-muted-foreground">
                <Badge variant={stageVariant(selected.error_stage)}>
                  {selected.error_stage ?? "unknown"}
                </Badge>
                <span className="font-mono text-foreground">
                  {selected.source_lang} / {selected.arch} / {selected.opt_level}
                </span>
                <span className="h-3 w-px bg-border" aria-hidden="true" />
                <span>{selected.domain}</span>
                <span className="ml-auto font-mono tabular-nums text-subtle-foreground">
                  {formatRelativeTime(selected.updated_at)}
                </span>
              </div>
              <CodeBlock
                label="Error output"
                code={selected.error_message || "No diagnostic message recorded."}
                showLineNumbers={false}
              />
            </>
          ) : (
            <EmptyState
              title="Failure not on current page"
              description="Clear filters or return to the failure list to inspect another job."
            />
          )}
        </section>
      )}
    </div>
  );
}
