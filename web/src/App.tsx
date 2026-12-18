import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Cpu,
  FileArchive,
  FileCode2,
  HardDrive,
  Loader2,
  PanelLeft,
  Pause,
  Play,
  RefreshCw,
  Settings,
  SlidersHorizontal,
} from "lucide-react";
import { CommandPalette } from "@/components/CommandPalette";
import { Button } from "@/components/ui/button";
import { api, type OverviewData } from "@/lib/api";
import { cn, formatNumber } from "@/lib/utils";
import { BatchView } from "@/views/BatchView";
import { FailuresView } from "@/views/FailuresView";
import { OverviewView, type SampleFilterPatch } from "@/views/OverviewView";
import { PlaygroundView } from "@/views/PlaygroundView";
import { SamplesView } from "@/views/SamplesView";
import { loadUiPrefs, SettingsView } from "@/views/SettingsView";

type Route = "overview" | "samples" | "failures" | "batches" | "playground" | "settings";
type StreamState = "connecting" | "live" | "paused" | "disconnected";

function overviewChanged(prev: OverviewData | null, next: OverviewData): boolean {
  return (
    !prev ||
    prev.total !== next.total ||
    prev.running !== next.running ||
    prev.last_updated !== next.last_updated ||
    prev.db_exists !== next.db_exists
  );
}

export function App() {
  const [route, setRoute] = useState<Route>("overview");
  const [railExpanded, setRailExpanded] = useState(() => loadUiPrefs().defaultSidebarExpanded);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [pendingSampleFilter, setPendingSampleFilter] = useState<SampleFilterPatch | null>(null);

  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [streamState, setStreamState] = useState<StreamState>("connecting");
  const [paused, setPaused] = useState(() => !loadUiPrefs().autoConnectLive);
  const [refreshTick, setRefreshTick] = useState(0);
  const [exportingParquet, setExportingParquet] = useState(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);

  const [selectedSample, setSelectedSample] = useState<string | null>(null);
  const [selectedFailure, setSelectedFailure] = useState<string | null>(null);
  const [failureStage, setFailureStage] = useState("");

  const fetchOverview = useCallback(async (forceTick = false) => {
    try {
      const data = await api.overview();
      setOverview((prev) => {
        if (forceTick || overviewChanged(prev, data)) {
          setRefreshTick((t) => t + 1);
        }
        return data;
      });
      setOverviewError(null);
    } catch (err: unknown) {
      setOverviewError(err instanceof Error ? err.message : "Connection failed");
    } finally {
      setOverviewLoading(false);
    }
  }, []);

  useEffect(() => {
    if (paused) {
      setStreamState("paused");
      return;
    }

    let cancelled = false;
    let pollTimer: number | null = null;
    let receivedSse = false;

    const startPolling = () => {
      if (pollTimer !== null || cancelled) return;
      pollTimer = window.setInterval(() => {
        void api
          .overview()
          .then((data) => {
            if (cancelled) return;
            setOverview((prev) => {
              if (overviewChanged(prev, data)) setRefreshTick((t) => t + 1);
              return data;
            });
            setOverviewError(null);
            setOverviewLoading(false);
            setStreamState("live");
          })
          .catch(() => {
            if (!cancelled) setStreamState("disconnected");
          });
      }, 5000);
    };

    setStreamState("connecting");
    void fetchOverview(false).then(() => {
      if (!cancelled) {
        setStreamState((s) => (s === "connecting" ? "live" : s));
      }
    });

    const source = new EventSource("/api/events");

    source.addEventListener("overview", (event) => {
      if (cancelled) return;
      try {
        const data = JSON.parse((event as MessageEvent<string>).data) as OverviewData;
        receivedSse = true;
        if (pollTimer !== null) {
          window.clearInterval(pollTimer);
          pollTimer = null;
        }
        setOverview((prev) => {
          if (overviewChanged(prev, data)) setRefreshTick((t) => t + 1);
          return data;
        });
        setOverviewError(null);
        setOverviewLoading(false);
        setStreamState("live");
      } catch {
        // Ignore malformed SSE frames
      }
    });

    source.onerror = () => {
      if (cancelled) return;
      startPolling();
    };

    const fallbackTimer = window.setTimeout(() => {
      if (!receivedSse && !cancelled) startPolling();
    }, 8000);

    return () => {
      cancelled = true;
      window.clearTimeout(fallbackTimer);
      if (pollTimer !== null) window.clearInterval(pollTimer);
      source.close();
    };
  }, [paused, fetchOverview]);

  const navItems: Array<{
    id: Route;
    label: string;
    icon: typeof Activity;
    count?: number;
  }> = [
    { id: "overview", label: "Overview", icon: Activity },
    { id: "samples", label: "Samples", icon: FileCode2, count: overview?.verified },
    { id: "failures", label: "Failures", icon: AlertTriangle, count: overview?.failed },
    { id: "batches", label: "Batches", icon: SlidersHorizontal },
    { id: "playground", label: "Playground", icon: Cpu },
  ];

  function openSample(jobKey: string) {
    setSelectedSample(jobKey);
    setRoute("samples");
  }

  function openFailure(jobKey: string) {
    setFailureStage("");
    setSelectedFailure(jobKey);
    setRoute("failures");
  }

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((open) => !open);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  function selectStage(stage: string) {
    setFailureStage(stage);
    setSelectedFailure(null);
    setRoute("failures");
  }

  function filterSamples(filter: SampleFilterPatch) {
    setPendingSampleFilter(filter);
    setSelectedSample(null);
    setRoute("samples");
  }

  const statusLabel =
    streamState === "live"
      ? overview?.db_exists
        ? "Live"
        : "Waiting for DB"
      : streamState === "paused"
        ? "Paused"
        : streamState === "connecting"
          ? "Connecting"
          : "Reconnecting";

  const activeTitle =
    route === "overview"
      ? "Overview"
      : route === "samples"
        ? "Samples"
        : route === "failures"
          ? "Failures"
          : route === "batches"
            ? "Batches"
            : route === "playground"
              ? "Playground"
              : "Settings";
  const activeKey = route === "samples" ? selectedSample : route === "failures" ? selectedFailure : null;

  return (
    <div className="flex h-dvh w-full flex-col overflow-hidden bg-canvas">
      {/* Top bar sitting directly on obsidian shell */}
      <header className="flex h-12 shrink-0 items-center justify-between gap-3 px-3.5 text-sm">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            onClick={() => setRailExpanded((e) => !e)}
            className="hidden size-8 items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-surface hover:text-foreground md:inline-flex cursor-pointer"
            aria-label={railExpanded ? "Collapse sidebar" : "Expand sidebar"}
            title={railExpanded ? "Collapse sidebar" : "Expand sidebar"}
          >
            <PanelLeft className="size-4" strokeWidth={1.75} />
          </button>
          <img
            src="/logo.png"
            alt="OpenDecompile"
            className="size-6 shrink-0 rounded-[5px] border border-border-strong object-cover"
          />
          <span className="font-semibold tracking-[-0.01em] text-foreground">OpenDecompile</span>
          <span className="hidden text-subtle-foreground sm:inline" aria-hidden="true">
            /
          </span>
          <span className="hidden text-muted-foreground sm:inline">{activeTitle}</span>
          {activeKey && (
            <>
              <span className="hidden text-subtle-foreground md:inline" aria-hidden="true">
                /
              </span>
              <span className="hidden truncate font-mono text-xs text-subtle-foreground md:inline">
                {activeKey}
              </span>
            </>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2.5">
          {overview?.db_exists && overview.verified > 0 && (
            <Button
              variant="secondary"
              size="sm"
              disabled={exportingParquet}
              onClick={() => {
                setExportingParquet(true);
                setExportNotice(null);
                void api
                  .exportParquet()
                  .then((res) => {
                    setExportNotice(
                      `Parquet: ${formatNumber(res.train_count)}t / ${formatNumber(res.test_count)}v`
                    );
                    window.setTimeout(() => setExportNotice(null), 5000);
                  })
                  .catch((err: unknown) => {
                    setExportNotice(err instanceof Error ? err.message : "Export failed");
                    window.setTimeout(() => setExportNotice(null), 5000);
                  })
                  .finally(() => setExportingParquet(false));
              }}
              className="hidden h-7 px-2.5 text-xs sm:inline-flex"
              title="Export verified samples to Parquet & JSONL"
            >
              {exportingParquet ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <FileArchive className="size-3.5 text-primary" />
              )}
              <span>{exportNotice ?? "Export Parquet"}</span>
            </Button>
          )}
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="hidden items-center gap-1 rounded border border-border bg-surface px-2 py-1 font-mono text-xs text-muted-foreground transition-colors hover:border-border-strong hover:text-foreground sm:inline-flex cursor-pointer"
            title="Quick jump (Cmd/Ctrl+K)"
          >
            ⌘K
          </button>
          {overview?.free_disk_gb !== null && overview?.free_disk_gb !== undefined && (
            <span className="hidden items-center gap-1.5 text-xs tabular-nums text-subtle-foreground sm:inline-flex">
              <HardDrive className="size-3.5" strokeWidth={1.75} />
              {overview.free_disk_gb.toFixed(1)} GB
            </span>
          )}
          <span className="hidden h-4 w-px bg-border sm:inline-block" aria-hidden="true" />
          <span
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium tabular-nums",
              streamState === "live" && overview?.db_exists
                ? "border-success/25 bg-success-soft text-success"
                : streamState === "disconnected"
                  ? "border-destructive/25 bg-destructive-soft text-destructive"
                  : "border-border bg-surface text-muted-foreground"
            )}
          >
            {streamState === "live" && overview?.db_exists && (
              <span className="size-1.5 animate-pulse rounded-full bg-success" aria-hidden="true" />
            )}
            {statusLabel}
          </span>
          <div className="flex items-center gap-0.5">
            <Button
              variant="ghost"
              size="icon"
              onClick={() => void fetchOverview(true)}
              aria-label="Refresh now"
              title="Refresh now"
            >
              <RefreshCw className="size-4" strokeWidth={1.75} />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setPaused((p) => !p)}
              aria-label={paused ? "Resume live updates" : "Pause live updates"}
              title={paused ? "Resume live updates" : "Pause live updates"}
            >
              {paused ? (
                <Play className="size-4" strokeWidth={1.75} />
              ) : (
                <Pause className="size-4" strokeWidth={1.75} />
              )}
            </Button>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setRoute("settings")}
              className={cn(route === "settings" && "bg-selection text-primary")}
              aria-label="Settings"
              title="Settings"
            >
              <Settings className="size-4" strokeWidth={1.75} />
            </Button>
          </div>
        </div>
      </header>

      {/* Workspace row: left navigation rail + floating islands */}
      <div className="flex min-h-0 flex-1 gap-2 px-2 pb-2">
        <aside
          aria-label="Primary"
          className={cn(
            "hidden shrink-0 flex-col justify-between pt-1 md:flex",
            railExpanded ? "w-[216px] pr-1" : "w-11 items-center"
          )}
        >
          <nav className={cn("flex flex-col gap-1", railExpanded ? "w-full" : "items-center")}>
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = route === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setRoute(item.id)}
                  aria-current={active ? "page" : undefined}
                  aria-label={item.label}
                  title={
                    !railExpanded
                      ? item.count !== undefined && overview?.db_exists
                        ? `${item.label} (${formatNumber(item.count)})`
                        : item.label
                      : undefined
                  }
                  className={cn(
                    "relative inline-flex items-center rounded-lg text-sm font-medium transition-colors duration-150 cursor-pointer",
                    railExpanded ? "h-9 w-full justify-between px-3" : "size-10 justify-center",
                    active
                      ? "bg-selection text-foreground before:absolute before:inset-y-1.5 before:left-0 before:w-[3px] before:rounded-r before:bg-primary"
                      : "text-muted-foreground hover:bg-surface hover:text-foreground"
                  )}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon
                      className={cn("size-4 shrink-0", active && "text-primary")}
                      strokeWidth={1.75}
                    />
                    {railExpanded && <span>{item.label}</span>}
                  </span>
                  {railExpanded && item.count !== undefined && overview?.db_exists && (
                    <span className="font-mono text-xs tabular-nums text-subtle-foreground">
                      {formatNumber(item.count)}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {railExpanded && (
            <div className="px-3 pb-1 text-xs text-subtle-foreground">SQLite read-only</div>
          )}
        </aside>

        {/* Main workspace island(s) */}
        <main className="flex min-h-0 min-w-0 flex-1 flex-col gap-1.5">
          {/* Compact mobile switcher strip */}
          <nav
            aria-label="Mobile navigation"
            className="island flex h-9 shrink-0 items-center justify-around px-1 md:hidden"
          >
            {navItems.map((item) => {
              const active = route === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setRoute(item.id)}
                  className={cn(
                    "rounded-md px-3 py-1 text-xs font-medium transition-colors duration-150",
                    active ? "bg-selection text-foreground" : "text-muted-foreground"
                  )}
                >
                  {item.label}
                  {item.count !== undefined && overview?.db_exists
                    ? ` ${formatNumber(item.count)}`
                    : ""}
                </button>
              );
            })}
          </nav>

          <div className="flex min-h-0 min-w-0 flex-1">
            {route === "overview" && (
              <OverviewView
                data={overview}
                loading={overviewLoading}
                error={overviewError}
                onOpenSample={openSample}
                onOpenFailure={openFailure}
                onSelectStage={selectStage}
                onFilterSamples={filterSamples}
              />
            )}
            {route === "samples" && (
              <SamplesView
                selectedJobKey={selectedSample}
                onSelectJobKey={setSelectedSample}
                initialFilter={pendingSampleFilter}
                onConsumeInitialFilter={() => setPendingSampleFilter(null)}
                refreshTick={refreshTick}
              />
            )}
            {route === "failures" && (
              <FailuresView
                selectedJobKey={selectedFailure}
                onSelectJobKey={setSelectedFailure}
                initialStage={failureStage}
                onStageChange={setFailureStage}
                refreshTick={refreshTick}
              />
            )}
            {route === "batches" && <BatchView />}
            {route === "playground" && <PlaygroundView />}
            {route === "settings" && (
              <SettingsView onPrefsChanged={(prefs) => setRailExpanded(prefs.defaultSidebarExpanded)} />
            )}
          </div>
        </main>
      </div>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        onNavigate={setRoute}
        onJumpSample={openSample}
      />
    </div>
  );
}
