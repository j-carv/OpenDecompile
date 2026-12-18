import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Loader2, Search, X } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/dropdown";
import { Input } from "@/components/ui/input";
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

const PAGE_SIZE = 30;
type FailureFacets = PaginatedResponse<FailureItem>["facets"];

const EMPTY_FACETS: FailureFacets = {
  source_lang: [],
  arch: [],
  opt_level: [],
  domain: [],
  error_stage: [],
};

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

  const listScrollRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const appendControllerRef = useRef<AbortController | null>(null);

  const [items, setItems] = useState<FailureItem[]>([]);
  const [total, setTotal] = useState(0);
  const [dbExists, setDbExists] = useState(false);
  const [facets, setFacets] = useState<FailureFacets>(EMPTY_FACETS);
  const [loadedOnce, setLoadedOnce] = useState(false);
  const [grouped, setGrouped] = useState<GroupedFailuresResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedSearch(search);
    }, 220);
    return () => window.clearTimeout(t);
  }, [search]);

  useEffect(() => {
    const controller = new AbortController();
    appendControllerRef.current?.abort();
    setLoadingMore(false);
    setLoading(true);
    api
      .failures(
        {
          q: debouncedSearch,
          stage: initialStage,
          lang,
          arch,
          limit: PAGE_SIZE,
          offset: 0,
          include_facets: true,
        },
        controller.signal
      )
      .then((res) => {
        setItems(res.items);
        setTotal(res.total);
        setDbExists(res.db_exists);
        setFacets(res.facets);
        setLoadedOnce(true);
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load failures");
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, [debouncedSearch, initialStage, lang, arch, refreshTick]);

  const hasMore = items.length < total;

  const loadMore = useCallback(() => {
    if (loading || loadingMore || !hasMore) return;
    appendControllerRef.current?.abort();
    const controller = new AbortController();
    appendControllerRef.current = controller;
    setLoadingMore(true);
    api
      .failures(
        {
          q: debouncedSearch,
          stage: initialStage,
          lang,
          arch,
          limit: PAGE_SIZE,
          offset: items.length,
          include_facets: false,
        },
        controller.signal
      )
      .then((res) => {
        setItems((prev) => {
          const seen = new Set(prev.map((i) => i.job_key));
          const merged = [...prev];
          for (const row of res.items) {
            if (!seen.has(row.job_key)) {
              seen.add(row.job_key);
              merged.push(row);
            }
          }
          return merged;
        });
        setTotal(res.total);
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load more failures");
      })
      .finally(() => setLoadingMore(false));
  }, [loading, loadingMore, hasMore, debouncedSearch, initialStage, lang, arch, items.length]);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    const root = listScrollRef.current;
    if (mode !== "list" || !sentinel || !root || !hasMore || loadingMore || loading) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          loadMore();
        }
      },
      { root, rootMargin: "220px" }
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [mode, hasMore, loadingMore, loading, loadMore]);

  useEffect(() => {
    return () => appendControllerRef.current?.abort();
  }, []);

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

  const selected = items.find((i) => i.job_key === selectedJobKey) ?? null;
  const hasFilters = Boolean(search || initialStage || lang || arch);
  const remaining = Math.max(0, total - items.length);

  function clearFilters() {
    setSearch("");
    setDebouncedSearch("");
    onStageChange("");
    setLang("");
    setArch("");
  }

  return (
    <div className="flex h-full min-h-0 flex-1 gap-2">
      <section
        className={cn(
          "island flex min-h-0 flex-col overflow-hidden",
          selectedJobKey ? "hidden w-full shrink-0 lg:flex lg:w-[380px] xl:w-[410px]" : "flex-1"
        )}
      >
        <header className="flex h-11 shrink-0 items-center justify-between gap-2 border-b border-border px-4">
          <div className="flex items-baseline gap-2.5">
            <h1 className="text-sm font-semibold text-foreground">Failures</h1>
            {dbExists && (
              <span className="font-mono text-xs tabular-nums text-subtle-foreground">
                {formatNumber(total)}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            {hasFilters && (
              <Button variant="ghost" size="sm" onClick={clearFilters}>
                Clear
              </Button>
            )}
            <div className="flex items-center rounded-md border border-border bg-surface p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setMode("list")}
                className={cn(
                  "rounded px-2.5 py-1 font-medium transition-colors cursor-pointer",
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
                  "rounded px-2.5 py-1 font-medium transition-colors cursor-pointer",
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
            "shrink-0 border-b border-border p-3.5",
            selectedJobKey ? "space-y-2.5" : "flex flex-wrap items-center gap-2.5"
          )}
        >
          <div className={cn("relative", selectedJobKey ? "w-full" : "min-w-[240px] flex-1")}>
            <Search
              className="pointer-events-none absolute left-3 top-2.5 size-4 text-subtle-foreground"
              strokeWidth={1.75}
            />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search key, domain, or error"
              aria-label="Filter failures"
              className="pl-9"
            />
          </div>
          <div className={cn(selectedJobKey ? "grid grid-cols-3 gap-2" : "flex flex-wrap items-center gap-2")}>
            <Select
              ariaLabel="Stage"
              placeholder="All stages"
              value={initialStage}
              onValueChange={onStageChange}
              className={selectedJobKey ? "w-full" : "w-[140px]"}
              options={[
                { value: "", label: "All stages" },
                ...(facets.error_stage ?? []).map((v) => ({ value: v, label: v, mono: true })),
              ]}
            />
            <Select
              ariaLabel="Language"
              placeholder="All langs"
              value={lang}
              onValueChange={setLang}
              className={selectedJobKey ? "w-full" : "w-[130px]"}
              options={[
                { value: "", label: "All langs" },
                ...facets.source_lang.map((v) => ({ value: v, label: v, mono: true })),
              ]}
            />
            <Select
              ariaLabel="Architecture"
              placeholder="All archs"
              value={arch}
              onValueChange={setArch}
              className={selectedJobKey ? "w-full" : "w-[130px]"}
              options={[
                { value: "", label: "All archs" },
                ...facets.arch.map((v) => ({ value: v, label: v, mono: true })),
              ]}
            />
          </div>
        </div>

        {error && (
          <div className="border-b border-destructive/25 bg-destructive-soft px-4 py-2.5 text-sm text-destructive">
            {error}
          </div>
        )}

        {loading && !loadedOnce ? (
          <div className="space-y-2.5 p-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-16 w-full" />
            ))}
          </div>
        ) : !dbExists ? (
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
                  onClick={() => onSelectJobKey(g.sample_job_key)}
                  className="block w-full px-4 py-3 text-left transition-colors duration-100 hover:bg-surface-hover cursor-pointer"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-medium tabular-nums text-primary">
                        {formatNumber(g.count)}×
                      </span>
                      <Badge variant={stageVariant(g.stage)}>{g.stage}</Badge>
                    </div>
                    <span className="font-mono text-xs tabular-nums text-subtle-foreground">
                      {formatRelativeTime(g.last_seen)}
                    </span>
                  </div>
                  <p className="mt-1.5 truncate font-mono text-sm text-foreground">{g.signature}</p>
                  <p className="mt-0.5 truncate font-mono text-xs text-subtle-foreground">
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
          <div
            ref={listScrollRef}
            className="code-scroll min-h-0 flex-1 overflow-y-auto divide-y divide-border"
          >
            {items.map((item) => {
              const active = item.job_key === selectedJobKey;
              const firstLine = (item.error_message ?? "").split("\n")[0];
              return (
                <button
                  key={item.job_key}
                  type="button"
                  onClick={() => onSelectJobKey(item.job_key)}
                  className={cn(
                    "relative block w-full px-4 py-3 text-left transition-colors duration-100 cursor-pointer",
                    active
                      ? "bg-selection before:absolute before:inset-y-1.5 before:left-0 before:w-[3px] before:rounded-r before:bg-primary"
                      : "hover:bg-surface-hover"
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span
                      className={cn(
                        "truncate font-mono text-sm",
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
                    <p className="mt-1 truncate font-mono text-xs text-muted-foreground">
                      {firstLine}
                    </p>
                  )}
                  <div className="mt-1 flex items-center justify-between gap-2 font-mono text-xs text-subtle-foreground">
                    <span>
                      {item.source_lang} / {item.arch} / {item.opt_level}
                    </span>
                    <span className="tabular-nums">{formatRelativeTime(item.updated_at)}</span>
                  </div>
                </button>
              );
            })}

            <div ref={sentinelRef} className="px-4 py-3 text-center">
              {loadingMore ? (
                <span className="inline-flex items-center gap-2 text-xs text-muted-foreground">
                  <Loader2 className="size-3.5 animate-spin" />
                  Loading more failures...
                </span>
              ) : hasMore ? (
                <Button variant="secondary" size="sm" onClick={loadMore}>
                  Load more ({formatNumber(remaining)} remaining)
                </Button>
              ) : (
                <span className="text-xs text-subtle-foreground">
                  Showing all {formatNumber(items.length)} failures
                </span>
              )}
            </div>
          </div>
        )}

        {mode === "list" && loadedOnce && total > 0 && (
          <footer className="flex h-10 shrink-0 items-center justify-between border-t border-border px-4 text-xs text-muted-foreground">
            <span className="font-mono tabular-nums">
              Loaded {formatNumber(items.length)} of {formatNumber(total)}
            </span>
            {loading && <Loader2 className="size-3.5 animate-spin text-muted-foreground" />}
          </footer>
        )}
      </section>

      {selectedJobKey && (
        <section className="island flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <header className="flex h-11 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
            <div className="flex min-w-0 items-center gap-2">
              <Button
                variant="ghost"
                size="icon"
                onClick={() => onSelectJobKey(null)}
                className="lg:hidden"
                aria-label="Back to failures"
              >
                <ArrowLeft className="size-4" strokeWidth={1.75} />
              </Button>
              <h2 className="truncate font-mono text-sm font-medium text-foreground">
                {selectedJobKey}
              </h2>
            </div>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => onSelectJobKey(null)}
              aria-label="Close inspector"
            >
              <X className="size-4" strokeWidth={1.75} />
            </Button>
          </header>

          {selected ? (
            <>
              <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-border bg-surface/40 px-4 py-2 text-xs text-muted-foreground">
                <Badge variant={stageVariant(selected.error_stage)}>
                  {selected.error_stage ?? "unknown"}
                </Badge>
                <span className="font-mono text-foreground">
                  {selected.source_lang} / {selected.arch} / {selected.opt_level}
                </span>
                <span className="h-3.5 w-px bg-border" aria-hidden="true" />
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
              title="Failure not yet loaded"
              description="Scroll down to load more entries or search for this job_key to inspect it."
            />
          )}
        </section>
      )}
    </div>
  );
}
