import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, Copy, Download, Loader2, Search, X } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { DiffView } from "@/components/DiffView";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/dropdown";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, type PaginatedResponse, type SampleDetail, type SampleSummary } from "@/lib/api";
import { cn, formatNumber, formatRelativeTime } from "@/lib/utils";
import type { SampleFilterPatch } from "@/views/OverviewView";

interface SamplesViewProps {
  selectedJobKey: string | null;
  onSelectJobKey: (jobKey: string | null) => void;
  initialFilter?: SampleFilterPatch | null;
  onConsumeInitialFilter?: () => void;
  refreshTick: number;
}

const PAGE_SIZE = 30;
type InspectorTab = "compare" | "pseudo" | "disasm" | "reasoning";
type SampleFacets = PaginatedResponse<SampleSummary>["facets"];

const EMPTY_FACETS: SampleFacets = {
  source_lang: [],
  arch: [],
  opt_level: [],
  domain: [],
};

function difficultyVariant(diff: string | null): "neutral" | "warning" | "accent" {
  if (diff === "hard") return "accent";
  if (diff === "medium") return "warning";
  return "neutral";
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

export function SamplesView({
  selectedJobKey,
  onSelectJobKey,
  initialFilter,
  onConsumeInitialFilter,
  refreshTick,
}: SamplesViewProps) {
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [lang, setLang] = useState("");
  const [arch, setArch] = useState("");
  const [optLevel, setOptLevel] = useState("");

  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("compare");
  const [compareMode, setCompareMode] = useState<"split" | "diff">("split");
  const [wrap, setWrap] = useState(false);
  const [copiedInfo, setCopiedInfo] = useState(false);

  const leftScrollRef = useRef<HTMLDivElement | null>(null);
  const rightScrollRef = useRef<HTMLDivElement | null>(null);
  const syncingScrollRef = useRef(false);
  const listScrollRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const detailCacheRef = useRef<Map<string, SampleDetail>>(new Map());
  const appendControllerRef = useRef<AbortController | null>(null);

  const [items, setItems] = useState<SampleSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [dbExists, setDbExists] = useState(false);
  const [facets, setFacets] = useState<SampleFacets>(EMPTY_FACETS);
  const [loadedOnce, setLoadedOnce] = useState(false);
  const [listLoading, setListLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [detail, setDetail] = useState<SampleDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    if (!initialFilter) return;
    setLang(initialFilter.lang ?? "");
    setArch(initialFilter.arch ?? "");
    setOptLevel(initialFilter.opt_level ?? "");
    onConsumeInitialFilter?.();
  }, [initialFilter, onConsumeInitialFilter]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedSearch(search);
    }, 220);
    return () => window.clearTimeout(t);
  }, [search]);

  // Initial / filter / live-refresh load (resets to first page)
  useEffect(() => {
    const controller = new AbortController();
    appendControllerRef.current?.abort();
    setLoadingMore(false);
    setListLoading(true);
    api
      .samples(
        {
          q: debouncedSearch,
          lang,
          arch,
          opt_level: optLevel,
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
        setListError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setListError(err instanceof Error ? err.message : "Failed to load samples");
      })
      .finally(() => setListLoading(false));
    return () => controller.abort();
  }, [debouncedSearch, lang, arch, optLevel, refreshTick]);

  const hasMore = items.length < total;

  const loadMore = useCallback(() => {
    if (listLoading || loadingMore || !hasMore) return;
    appendControllerRef.current?.abort();
    const controller = new AbortController();
    appendControllerRef.current = controller;
    setLoadingMore(true);
    api
      .samples(
        {
          q: debouncedSearch,
          lang,
          arch,
          opt_level: optLevel,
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
        setListError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setListError(err instanceof Error ? err.message : "Failed to load more samples");
      })
      .finally(() => setLoadingMore(false));
  }, [listLoading, loadingMore, hasMore, debouncedSearch, lang, arch, optLevel, items.length]);

  // Infinite scroll sentinel
  useEffect(() => {
    const sentinel = sentinelRef.current;
    const root = listScrollRef.current;
    if (!sentinel || !root || !hasMore || loadingMore || listLoading) return;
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
  }, [hasMore, loadingMore, listLoading, loadMore]);

  useEffect(() => {
    return () => appendControllerRef.current?.abort();
  }, []);

  useEffect(() => {
    if (!selectedJobKey) {
      setDetail(null);
      setDetailError(null);
      return;
    }
    const cached = detailCacheRef.current.get(selectedJobKey);
    if (cached) {
      setDetail(cached);
      setDetailError(null);
      setDetailLoading(false);
      return;
    }
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError(null);
    api
      .sampleDetail(selectedJobKey, controller.signal)
      .then((res) => {
        if (detailCacheRef.current.size >= 40) {
          const oldest = detailCacheRef.current.keys().next().value;
          if (oldest) detailCacheRef.current.delete(oldest);
        }
        detailCacheRef.current.set(selectedJobKey, res);
        setDetail(res);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setDetailError(err instanceof Error ? err.message : "Failed to load sample detail");
        setDetail(null);
      })
      .finally(() => setDetailLoading(false));
    return () => controller.abort();
  }, [selectedJobKey]);

  // Keyboard-first IDE navigation: j/k (or arrows), 1-4 tabs, w wrap, Escape close
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey || isTypingTarget(e.target)) return;

      if (e.key === "Escape" && selectedJobKey) {
        onSelectJobKey(null);
        return;
      }
      if ((e.key === "j" || e.key === "ArrowDown") && items.length > 0) {
        e.preventDefault();
        const idx = selectedJobKey ? items.findIndex((i) => i.job_key === selectedJobKey) : -1;
        const next = items[Math.min(items.length - 1, idx + 1)];
        if (next) onSelectJobKey(next.job_key);
        return;
      }
      if ((e.key === "k" || e.key === "ArrowUp") && items.length > 0) {
        e.preventDefault();
        const idx = selectedJobKey ? items.findIndex((i) => i.job_key === selectedJobKey) : items.length;
        const prev = items[Math.max(0, idx - 1)];
        if (prev) onSelectJobKey(prev.job_key);
        return;
      }
      if (selectedJobKey) {
        if (e.key === "1") setInspectorTab("compare");
        else if (e.key === "2") setInspectorTab("pseudo");
        else if (e.key === "3") setInspectorTab("disasm");
        else if (e.key === "4") setInspectorTab("reasoning");
        else if (e.key === "w") setWrap((w) => !w);
        else if (e.key === "d" && inspectorTab === "compare") {
          setCompareMode((m) => (m === "split" ? "diff" : "split"));
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [items, selectedJobKey, onSelectJobKey, inspectorTab]);

  function syncScroll(source: HTMLDivElement, target: HTMLDivElement | null) {
    if (!target || syncingScrollRef.current) return;
    syncingScrollRef.current = true;
    target.scrollTop = source.scrollTop;
    window.requestAnimationFrame(() => {
      syncingScrollRef.current = false;
    });
  }

  const hasFilters = Boolean(search || lang || arch || optLevel);
  const remaining = Math.max(0, total - items.length);

  function clearFilters() {
    setSearch("");
    setDebouncedSearch("");
    setLang("");
    setArch("");
    setOptLevel("");
  }

  const siblings = detail?.siblings ?? [];

  return (
    <div className="flex h-full min-h-0 flex-1 gap-2">
      {/* Master list island */}
      <section
        className={cn(
          "island flex min-h-0 flex-col overflow-hidden",
          selectedJobKey ? "hidden w-full shrink-0 lg:flex lg:w-[360px] xl:w-[390px]" : "flex-1"
        )}
      >
        <header className="flex h-11 shrink-0 items-center justify-between border-b border-border px-4">
          <div className="flex items-baseline gap-2.5">
            <h1 className="text-sm font-semibold text-foreground">Samples</h1>
            {dbExists && (
              <span className="font-mono text-xs tabular-nums text-subtle-foreground">
                {formatNumber(total)}
              </span>
            )}
          </div>
          {hasFilters && (
            <Button variant="ghost" size="sm" onClick={clearFilters}>
              Clear
            </Button>
          )}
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
              placeholder="Filter by key or domain"
              aria-label="Filter samples"
              className="pl-9"
            />
          </div>
          <div className={cn(selectedJobKey ? "grid grid-cols-3 gap-2" : "flex flex-wrap items-center gap-2")}>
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
            <Select
              ariaLabel="Optimization"
              placeholder="All opts"
              value={optLevel}
              onValueChange={setOptLevel}
              className={selectedJobKey ? "w-full" : "w-[120px]"}
              options={[
                { value: "", label: "All opts" },
                ...facets.opt_level.map((v) => ({ value: v, label: v, mono: true })),
              ]}
            />
          </div>
        </div>

        {listError && (
          <div className="border-b border-destructive/25 bg-destructive-soft px-4 py-2.5 text-sm text-destructive">
            {listError}
          </div>
        )}

        {listLoading && !loadedOnce ? (
          <div className="space-y-2.5 p-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-14 w-full" />
            ))}
          </div>
        ) : !dbExists ? (
          <EmptyState
            title="No verified samples yet"
            description="Verified samples will appear here as soon as the pipeline writes to checkpoints.sqlite3."
          />
        ) : items.length === 0 ? (
          <EmptyState
            title="No matching samples"
            description={
              hasFilters
                ? "Try clearing one or more filters."
                : "No jobs have passed verification yet."
            }
          />
        ) : (
          <div
            ref={listScrollRef}
            className="code-scroll min-h-0 flex-1 overflow-y-auto divide-y divide-border"
          >
            {items.map((item) => {
              const active = item.job_key === selectedJobKey;
              return (
                <button
                  key={item.job_key}
                  type="button"
                  onClick={() => onSelectJobKey(item.job_key)}
                  className={cn(
                    "relative flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition-colors duration-100 cursor-pointer",
                    active
                      ? "bg-selection before:absolute before:inset-y-1.5 before:left-0 before:w-[3px] before:rounded-r before:bg-primary"
                      : "hover:bg-surface-hover"
                  )}
                >
                  <div className="min-w-0">
                    <div
                      className={cn(
                        "truncate font-mono text-sm",
                        active ? "font-medium text-foreground" : "text-secondary-foreground"
                      )}
                    >
                      {item.job_key}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-2 font-mono text-xs text-subtle-foreground">
                      <span className="font-sans text-muted-foreground">{item.domain}</span>
                      <span>{item.source_lang}</span>
                      <span>{item.arch}</span>
                      <span>{item.opt_level}</span>
                    </div>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    {item.difficulty && (
                      <Badge variant={difficultyVariant(item.difficulty)}>{item.difficulty}</Badge>
                    )}
                    <span className="font-mono text-xs tabular-nums text-subtle-foreground">
                      {formatRelativeTime(item.updated_at)}
                    </span>
                  </div>
                </button>
              );
            })}

            <div ref={sentinelRef} className="px-4 py-3 text-center">
              {loadingMore ? (
                <span className="inline-flex items-center gap-2 text-xs text-muted-foreground">
                  <Loader2 className="size-3.5 animate-spin" />
                  Loading more samples...
                </span>
              ) : hasMore ? (
                <Button variant="secondary" size="sm" onClick={loadMore}>
                  Load more ({formatNumber(remaining)} remaining)
                </Button>
              ) : (
                <span className="text-xs text-subtle-foreground">
                  Showing all {formatNumber(items.length)} samples
                </span>
              )}
            </div>
          </div>
        )}

        {loadedOnce && total > 0 && (
          <footer className="flex h-10 shrink-0 items-center justify-between border-t border-border px-4 text-xs text-muted-foreground">
            <span className="font-mono tabular-nums">
              Loaded {formatNumber(items.length)} of {formatNumber(total)}
            </span>
            {listLoading && <Loader2 className="size-3.5 animate-spin text-muted-foreground" />}
          </footer>
        )}
      </section>

      {/* Split inspector island */}
      {selectedJobKey && (
        <section className="island flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {detailLoading ? (
            <>
              <header className="flex h-11 shrink-0 items-center justify-between border-b border-border px-4">
                <span className="truncate font-mono text-sm text-muted-foreground">
                  {selectedJobKey}
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => onSelectJobKey(null)}
                  aria-label="Close inspector"
                >
                  <X className="size-4" strokeWidth={1.75} />
                </Button>
              </header>
              <div className="space-y-3 p-4">
                <Skeleton className="h-5 w-1/2" />
                <Skeleton className="h-80 w-full" />
              </div>
            </>
          ) : detailError || !detail ? (
            <>
              <header className="flex h-11 shrink-0 items-center justify-between border-b border-border px-4">
                <span className="truncate font-mono text-sm text-muted-foreground">
                  {selectedJobKey}
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => onSelectJobKey(null)}
                  aria-label="Close inspector"
                >
                  <X className="size-4" strokeWidth={1.75} />
                </Button>
              </header>
              <EmptyState
                title="Could not load sample"
                description={detailError ?? "This sample was not found in the checkpoint database."}
              />
            </>
          ) : (
            <Tabs
              value={inspectorTab}
              onValueChange={(v) => setInspectorTab(v as InspectorTab)}
              className="flex min-h-0 flex-1 flex-col"
            >
              <header className="flex h-11 shrink-0 items-center justify-between gap-3 border-b border-border px-3.5">
                <div className="flex h-full min-w-0 items-center gap-2">
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => onSelectJobKey(null)}
                    className="lg:hidden"
                    aria-label="Back to samples"
                  >
                    <ArrowLeft className="size-4" strokeWidth={1.75} />
                  </Button>
                  <TabsList>
                    <TabsTrigger value="compare">Compare</TabsTrigger>
                    <TabsTrigger value="pseudo">Ghidra pseudo-C</TabsTrigger>
                    <TabsTrigger value="disasm">Disassembly</TabsTrigger>
                    <TabsTrigger value="reasoning">Reasoning</TabsTrigger>
                  </TabsList>
                </div>
                <div className="flex min-w-0 items-center gap-2">
                  {inspectorTab === "compare" && (
                    <div className="flex items-center rounded-md border border-border bg-surface p-0.5 text-xs">
                      <button
                        type="button"
                        onClick={() => setCompareMode("split")}
                        className={cn(
                          "rounded px-2.5 py-1 font-medium transition-colors cursor-pointer",
                          compareMode === "split"
                            ? "bg-island text-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        )}
                      >
                        Split
                      </button>
                      <button
                        type="button"
                        onClick={() => setCompareMode("diff")}
                        className={cn(
                          "rounded px-2.5 py-1 font-medium transition-colors cursor-pointer",
                          compareMode === "diff"
                            ? "bg-island text-foreground"
                            : "text-muted-foreground hover:text-foreground"
                        )}
                      >
                        Diff
                      </button>
                    </div>
                  )}
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => onSelectJobKey(null)}
                    aria-label="Close inspector"
                  >
                    <X className="size-4" strokeWidth={1.75} />
                  </Button>
                </div>
              </header>

              <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-border bg-surface/40 px-4 py-2 text-xs text-muted-foreground">
                <Badge variant="success">verified</Badge>
                <span className="font-mono text-foreground">
                  {detail.source_lang}
                  {detail.compiler ? ` / ${detail.compiler}` : ""} / {detail.arch} /{" "}
                  {detail.opt_level}
                </span>
                <span className="h-3.5 w-px bg-border" aria-hidden="true" />
                <span>{detail.domain}</span>
                {detail.difficulty && (
                  <>
                    <span className="h-3.5 w-px bg-border" aria-hidden="true" />
                    <span>{detail.difficulty}</span>
                  </>
                )}
                {detail.fuzz_tests_passed !== null && (
                  <>
                    <span className="h-3.5 w-px bg-border" aria-hidden="true" />
                    <span className="font-mono tabular-nums">
                      {formatNumber(detail.fuzz_tests_passed)} fuzz
                    </span>
                  </>
                )}
                {detail.disasm_instructions !== null && (
                  <span className="font-mono tabular-nums text-subtle-foreground">
                    {formatNumber(detail.disasm_instructions)} insns
                  </span>
                )}
                {detail.branch_count !== null && (
                  <span className="font-mono tabular-nums text-subtle-foreground">
                    {formatNumber(detail.branch_count)} branches
                  </span>
                )}
                <div className="ml-auto flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      const snippet = [
                        `job_key: ${detail.job_key}`,
                        `source_group_id: ${detail.source_group_id}`,
                        `target: ${detail.source_lang} / ${detail.compiler ?? "?"} / ${detail.arch} / ${detail.opt_level}`,
                        `domain: ${detail.domain} | difficulty: ${detail.difficulty ?? "?"}`,
                      ].join("\n");
                      void navigator.clipboard?.writeText(snippet).then(() => {
                        setCopiedInfo(true);
                        window.setTimeout(() => setCopiedInfo(false), 1600);
                      });
                    }}
                    className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground cursor-pointer"
                    title="Copy sample ID and metadata"
                  >
                    {copiedInfo ? (
                      <>
                        <Check className="size-3.5 text-success" strokeWidth={1.75} />
                        Copied
                      </>
                    ) : (
                      <>
                        <Copy className="size-3.5" strokeWidth={1.75} />
                        Copy info
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const blob = new Blob([JSON.stringify(detail, null, 2)], {
                        type: "application/json",
                      });
                      const url = URL.createObjectURL(blob);
                      const a = document.createElement("a");
                      a.href = url;
                      a.download = `${detail.job_key}.json`;
                      a.click();
                      URL.revokeObjectURL(url);
                    }}
                    className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground cursor-pointer"
                    title="Download sample as JSON"
                  >
                    <Download className="size-3.5" strokeWidth={1.75} />
                    JSON
                  </button>
                </div>
              </div>

              {siblings.length > 1 && (
                <div className="flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-border px-4 py-2 text-xs">
                  <span className="shrink-0 text-subtle-foreground">Variants:</span>
                  {siblings.map((sib) => {
                    const isCurrent = sib.job_key === detail.job_key;
                    const label = [sib.arch, sib.compiler, sib.opt_level]
                      .filter(Boolean)
                      .join(" ");
                    return (
                      <button
                        key={sib.job_key}
                        type="button"
                        onClick={() => onSelectJobKey(sib.job_key)}
                        className={cn(
                          "shrink-0 rounded px-2.5 py-1 font-mono transition-colors cursor-pointer",
                          isCurrent
                            ? "bg-selection text-foreground font-medium"
                            : "text-muted-foreground hover:bg-surface-hover hover:text-foreground"
                        )}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
              )}

              <TabsContent
                value="compare"
                className={cn(
                  "min-h-0 flex-1",
                  compareMode === "split"
                    ? "grid grid-cols-1 divide-y divide-border xl:grid-cols-2 xl:divide-x xl:divide-y-0"
                    : "flex flex-col"
                )}
              >
                {compareMode === "split" ? (
                  <>
                    <CodeBlock
                      label="Original source"
                      code={detail.original_code}
                      language={detail.source_lang}
                      wrap={wrap}
                      onToggleWrap={() => setWrap((w) => !w)}
                      scrollRef={leftScrollRef}
                      onScroll={(e) => syncScroll(e.currentTarget, rightScrollRef.current)}
                    />
                    <CodeBlock
                      label="Reconstructed source"
                      code={detail.reconstructed_code}
                      language={detail.source_lang}
                      wrap={wrap}
                      onToggleWrap={() => setWrap((w) => !w)}
                      scrollRef={rightScrollRef}
                      onScroll={(e) => syncScroll(e.currentTarget, leftScrollRef.current)}
                    />
                  </>
                ) : (
                  <DiffView
                    original={detail.original_code}
                    reconstructed={detail.reconstructed_code}
                  />
                )}
              </TabsContent>

              <TabsContent value="pseudo" className="flex min-h-0 flex-1 flex-col">
                <CodeBlock
                  label="Ghidra pseudo-C (stripped)"
                  code={detail.ghidra_pseudo_c}
                  language="c"
                  wrap={wrap}
                  onToggleWrap={() => setWrap((w) => !w)}
                />
              </TabsContent>

              <TabsContent value="disasm" className="flex min-h-0 flex-1 flex-col">
                <CodeBlock
                  label={`Disassembly (${detail.arch})`}
                  code={detail.disassembly}
                  language={detail.arch === "aarch64" ? "armasm" : "x86asm"}
                  wrap={wrap}
                  onToggleWrap={() => setWrap((w) => !w)}
                />
              </TabsContent>

              <TabsContent
                value="reasoning"
                className="code-scroll min-h-0 flex-1 overflow-y-auto bg-canvas/55 p-6"
              >
                <div className="max-w-[76ch] whitespace-pre-wrap text-sm leading-[1.75] text-foreground">
                  {detail.reasoning_trace || "No reasoning trace recorded."}
                </div>
              </TabsContent>
            </Tabs>
          )}
        </section>
      )}
    </div>
  );
}
