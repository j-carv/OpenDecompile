import { useEffect, useState } from "react";
import { ArrowLeft, ChevronLeft, ChevronRight, Search, X } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, type PaginatedResponse, type SampleDetail, type SampleSummary } from "@/lib/api";
import { cn, formatNumber, formatRelativeTime } from "@/lib/utils";

interface SamplesViewProps {
  selectedJobKey: string | null;
  onSelectJobKey: (jobKey: string | null) => void;
  refreshTick: number;
}

const PAGE_SIZE = 40;

function difficultyVariant(diff: string | null): "neutral" | "warning" | "accent" {
  if (diff === "hard") return "accent";
  if (diff === "medium") return "warning";
  return "neutral";
}

export function SamplesView({ selectedJobKey, onSelectJobKey, refreshTick }: SamplesViewProps) {
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [lang, setLang] = useState("");
  const [arch, setArch] = useState("");
  const [optLevel, setOptLevel] = useState("");
  const [offset, setOffset] = useState(0);

  const [list, setList] = useState<PaginatedResponse<SampleSummary> | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);

  const [detail, setDetail] = useState<SampleDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setDebouncedSearch(search);
      setOffset(0);
    }, 200);
    return () => window.clearTimeout(t);
  }, [search]);

  useEffect(() => {
    const controller = new AbortController();
    setListLoading((prev) => (list === null ? true : prev));
    api
      .samples(
        {
          q: debouncedSearch,
          lang,
          arch,
          opt_level: optLevel,
          limit: PAGE_SIZE,
          offset,
        },
        controller.signal
      )
      .then((res) => {
        setList(res);
        setListError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setListError(err instanceof Error ? err.message : "Failed to load samples");
      })
      .finally(() => setListLoading(false));
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedSearch, lang, arch, optLevel, offset, refreshTick]);

  useEffect(() => {
    if (!selectedJobKey) {
      setDetail(null);
      setDetailError(null);
      return;
    }
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError(null);
    api
      .sampleDetail(selectedJobKey, controller.signal)
      .then((res) => setDetail(res))
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setDetailError(err instanceof Error ? err.message : "Failed to load sample detail");
        setDetail(null);
      })
      .finally(() => setDetailLoading(false));
    return () => controller.abort();
  }, [selectedJobKey]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && selectedJobKey) {
        onSelectJobKey(null);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedJobKey, onSelectJobKey]);

  const hasFilters = Boolean(search || lang || arch || optLevel);
  const items = list?.items ?? [];
  const total = list?.total ?? 0;
  const start = total === 0 ? 0 : offset + 1;
  const end = Math.min(total, offset + items.length);

  function clearFilters() {
    setSearch("");
    setDebouncedSearch("");
    setLang("");
    setArch("");
    setOptLevel("");
    setOffset(0);
  }

  return (
    <div className="flex h-full min-h-0 flex-1 gap-1.5">
      {/* Master list island */}
      <section
        className={cn(
          "island flex min-h-0 flex-col overflow-hidden",
          selectedJobKey ? "hidden w-full shrink-0 lg:flex lg:w-[320px] xl:w-[340px]" : "flex-1"
        )}
      >
        <header className="flex h-10 shrink-0 items-center justify-between border-b border-border px-3.5">
          <div className="flex items-baseline gap-2">
            <h1 className="text-xs font-semibold text-foreground">Samples</h1>
            {list?.db_exists && (
              <span className="font-mono text-[11px] tabular-nums text-subtle-foreground">
                {formatNumber(total)}
              </span>
            )}
          </div>
          {hasFilters && (
            <Button variant="ghost" size="sm" onClick={clearFilters} className="h-6 px-2 text-xs">
              Clear
            </Button>
          )}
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
              placeholder="Filter by key or domain"
              aria-label="Filter samples"
              className="pl-8"
            />
          </div>
          <div className={cn(selectedJobKey ? "grid grid-cols-3 gap-2" : "flex items-center gap-2")}>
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
            <NativeSelect
              aria-label="Optimization"
              placeholder="All opts"
              value={optLevel}
              onChange={(e) => {
                setOptLevel(e.target.value);
                setOffset(0);
              }}
            >
              {(list?.facets.opt_level ?? []).map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </NativeSelect>
          </div>
        </div>

        {listError && (
          <div className="border-b border-destructive/25 bg-destructive-soft px-4 py-2 text-xs text-destructive">
            {listError}
          </div>
        )}

        {listLoading && !list ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-12 w-full" />
            ))}
          </div>
        ) : !list?.db_exists ? (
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
          <div className="code-scroll min-h-0 flex-1 overflow-y-auto divide-y divide-border">
            {items.map((item) => {
              const active = item.job_key === selectedJobKey;
              return (
                <button
                  key={item.job_key}
                  type="button"
                  onClick={() => onSelectJobKey(item.job_key)}
                  className={cn(
                    "flex w-full items-center justify-between gap-3 px-3.5 py-2 text-left transition-colors duration-100 cursor-pointer",
                    active ? "bg-selection" : "hover:bg-surface-hover"
                  )}
                >
                  <div className="min-w-0">
                    <div
                      className={cn(
                        "truncate font-mono text-xs",
                        active ? "font-medium text-foreground" : "text-secondary-foreground"
                      )}
                    >
                      {item.job_key}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[11px] text-subtle-foreground">
                      <span className="font-sans text-muted-foreground">{item.domain}</span>
                      <span>{item.source_lang}</span>
                      <span>{item.arch}</span>
                      <span>{item.opt_level}</span>
                    </div>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-0.5">
                    {item.difficulty && (
                      <Badge variant={difficultyVariant(item.difficulty)}>{item.difficulty}</Badge>
                    )}
                    <span className="font-mono text-[10px] tabular-nums text-subtle-foreground">
                      {formatRelativeTime(item.updated_at)}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {total > PAGE_SIZE && (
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

      {/* Split inspector island */}
      {selectedJobKey && (
        <section className="island flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          {detailLoading ? (
            <>
              <header className="flex h-10 shrink-0 items-center justify-between border-b border-border px-3.5">
                <span className="truncate font-mono text-xs text-muted-foreground">
                  {selectedJobKey}
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => onSelectJobKey(null)}
                  aria-label="Close inspector"
                >
                  <X className="size-3.5" strokeWidth={1.75} />
                </Button>
              </header>
              <div className="space-y-3 p-4">
                <Skeleton className="h-5 w-1/2" />
                <Skeleton className="h-80 w-full" />
              </div>
            </>
          ) : detailError || !detail ? (
            <>
              <header className="flex h-10 shrink-0 items-center justify-between border-b border-border px-3.5">
                <span className="truncate font-mono text-xs text-muted-foreground">
                  {selectedJobKey}
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  onClick={() => onSelectJobKey(null)}
                  aria-label="Close inspector"
                >
                  <X className="size-3.5" strokeWidth={1.75} />
                </Button>
              </header>
              <EmptyState
                title="Could not load sample"
                description={detailError ?? "This sample was not found in the checkpoint database."}
              />
            </>
          ) : (
            <Tabs defaultValue="compare" className="flex min-h-0 flex-1 flex-col">
              {/* Integrated IDE editor tab bar */}
              <header className="flex h-10 shrink-0 items-center justify-between gap-3 border-b border-border px-3">
                <div className="flex h-full min-w-0 items-center gap-2">
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => onSelectJobKey(null)}
                    className="lg:hidden"
                    aria-label="Back to samples"
                  >
                    <ArrowLeft className="size-3.5" strokeWidth={1.75} />
                  </Button>
                  <TabsList>
                    <TabsTrigger value="compare">Compare</TabsTrigger>
                    <TabsTrigger value="pseudo">Ghidra pseudo-C</TabsTrigger>
                    <TabsTrigger value="disasm">Disassembly</TabsTrigger>
                    <TabsTrigger value="reasoning">Reasoning</TabsTrigger>
                  </TabsList>
                </div>
                <div className="flex min-w-0 items-center gap-2">
                  <span className="hidden truncate font-mono text-[11px] text-subtle-foreground xl:inline">
                    {detail.job_key}
                  </span>
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => onSelectJobKey(null)}
                    aria-label="Close inspector"
                  >
                    <X className="size-3.5" strokeWidth={1.75} />
                  </Button>
                </div>
              </header>

              {/* Single clean metadata strip (replaces 9-badge pill soup) */}
              <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-surface/40 px-3.5 py-1.5 text-[11px] text-muted-foreground">
                <Badge variant="success">verified</Badge>
                <span className="font-mono text-foreground">
                  {detail.source_lang}
                  {detail.compiler ? ` / ${detail.compiler}` : ""} / {detail.arch} /{" "}
                  {detail.opt_level}
                </span>
                <span className="h-3 w-px bg-border" aria-hidden="true" />
                <span>{detail.domain}</span>
                {detail.difficulty && (
                  <>
                    <span className="h-3 w-px bg-border" aria-hidden="true" />
                    <span>{detail.difficulty}</span>
                  </>
                )}
                {detail.fuzz_tests_passed !== null && (
                  <>
                    <span className="h-3 w-px bg-border" aria-hidden="true" />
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
              </div>

                <TabsContent
                  value="compare"
                  className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-border xl:grid-cols-2 xl:divide-x xl:divide-y-0"
                >
                  <CodeBlock
                    label="Original source"
                    code={detail.original_code}
                    language={detail.source_lang}
                  />
                  <CodeBlock
                    label="Reconstructed source"
                    code={detail.reconstructed_code}
                    language={detail.source_lang}
                  />
                </TabsContent>

                <TabsContent value="pseudo" className="flex min-h-0 flex-1 flex-col">
                  <CodeBlock
                    label="Ghidra pseudo-C (stripped)"
                    code={detail.ghidra_pseudo_c}
                    language="c"
                  />
                </TabsContent>

                <TabsContent value="disasm" className="flex min-h-0 flex-1 flex-col">
                  <CodeBlock
                    label={`Disassembly (${detail.arch})`}
                    code={detail.disassembly}
                    language={detail.arch === "aarch64" ? "armasm" : "x86asm"}
                  />
                </TabsContent>

                <TabsContent
                  value="reasoning"
                  className="code-scroll min-h-0 flex-1 overflow-y-auto bg-canvas/55 p-6"
                >
                  <div className="max-w-[72ch] whitespace-pre-wrap text-[13.5px] leading-[1.7] text-foreground">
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
