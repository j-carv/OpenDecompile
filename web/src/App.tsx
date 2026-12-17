import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Cpu,
  FileCode2,
  HardDrive,
  PanelLeft,
  Pause,
  Play,
  RefreshCw,
} from "lucide-react";
import { CommandPalette } from "@/components/CommandPalette";
import { Button } from "@/components/ui/button";
import { api, type OverviewData } from "@/lib/api";
import { cn, formatNumber } from "@/lib/utils";
import { FailuresView } from "@/views/FailuresView";
import { OverviewView, type SampleFilterPatch } from "@/views/OverviewView";
import { PlaygroundView } from "@/views/PlaygroundView";
import { SamplesView } from "@/views/SamplesView";

type Route = "overview" | "samples" | "failures" | "playground";
type StreamState = "connecting" | "live" | "paused" | "disconnected";

export function App() {
  const [route, setRoute] = useState<Route>("overview");
  const [railExpanded, setRailExpanded] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [pendingSampleFilter, setPendingSampleFilter] = useState<SampleFilterPatch | null>(null);

  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [streamState, setStreamState] = useState<StreamState>("connecting");
  const [paused, setPaused] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);

  const [selectedSample, setSelectedSample] = useState<string | null>(null);
  const [selectedFailure, setSelectedFailure] = useState<string | null>(null);
  const [failureStage, setFailureStage] = useState("");

  const fetchOverview = useCallback(async () => {
    try {
      const data = await api.overview();
      setOverview(data);
      setOverviewError(null);
      setRefreshTick((t) => t + 1);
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
              const changed =
                !prev ||
                prev.total !== data.total ||
                prev.running !== data.running ||
                prev.last_updated !== data.last_updated ||
                prev.db_exists !== data.db_exists;
              if (changed) setRefreshTick((t) => t + 1);
              return data;
            });
            setOverviewError(null);
            setOverviewLoading(false);
            setStreamState("live");
          })
          .catch(() => {
            if (!cancelled) setStreamState("disconnected");
          });
      }, 2500);
    };

    setStreamState("connecting");
    void fetchOverview().then(() => {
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
        setOverview(data);
        setOverviewError(null);
        setOverviewLoading(false);
        setStreamState("live");
        setRefreshTick((t) => t + 1);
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
    }, 3000);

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

  const activeTitle = route === "overview" ? "Overview" : route === "samples" ? "Samples" : "Failures";
  const activeKey = route === "samples" ? selectedSample : route === "failures" ? selectedFailure : null;

  return (
    <div className="flex h-dvh w-full flex-col overflow-hidden bg-canvas">
      {/* Slim JetBrains/Antigravity-style top bar sitting directly on obsidian shell */}
      <header className="flex h-9 shrink-0 items-center justify-between gap-3 px-2.5 text-xs">
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={() => setRailExpanded((e) => !e)}
            className="hidden size-6 items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-surface hover:text-foreground md:inline-flex cursor-pointer"
            aria-label={railExpanded ? "Collapse sidebar" : "Expand sidebar"}
            title={railExpanded ? "Collapse sidebar" : "Expand sidebar"}
          >
            <PanelLeft className="size-3.5" strokeWidth={1.75} />
          </button>
          <img
            src="/logo.png"
            alt="OpenDecompile"
            className="size-5 shrink-0 rounded-[4px] border border-border-strong object-cover"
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
              <span className="hidden truncate font-mono text-[11px] text-subtle-foreground md:inline">
                {activeKey}
              </span>
            </>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2.5">
          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            className="hidden items-center gap-1 rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground transition-colors hover:border-border-strong hover:text-foreground sm:inline-flex cursor-pointer"
            title="Quick jump (Cmd/Ctrl+K)"
          >
            ⌘K
          </button>
          {overview?.free_disk_gb !== null && overview?.free_disk_gb !== undefined && (
            <span className="hidden items-center gap-1 tabular-nums text-subtle-foreground sm:inline-flex">
              <HardDrive className="size-3" strokeWidth={1.75} />
              {overview.free_disk_gb.toFixed(1)} GB
            </span>
          )}
          <span className="hidden h-3 w-px bg-border sm:inline-block" aria-hidden="true" />
          <span
            className={cn(
              "font-medium tabular-nums",
              streamState === "live" && overview?.db_exists
                ? "text-success"
                : streamState === "disconnected"
                  ? "text-destructive"
                  : "text-muted-foreground"
            )}
          >
            {statusLabel}
          </span>
          <div className="flex items-center gap-0.5">
            <Button
              variant="ghost"
              size="icon"
              onClick={() => void fetchOverview()}
              className="size-6"
              aria-label="Refresh now"
              title="Refresh now"
            >
              <RefreshCw className="size-3" strokeWidth={1.75} />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setPaused((p) => !p)}
              className="size-6"
              aria-label={paused ? "Resume live updates" : "Pause live updates"}
              title={paused ? "Resume live updates" : "Pause live updates"}
            >
              {paused ? (
                <Play className="size-3" strokeWidth={1.75} />
              ) : (
                <Pause className="size-3" strokeWidth={1.75} />
              )}
            </Button>
          </div>
        </div>
      </header>

      {/* Workspace row: slim left tool rail + floating islands */}
      <div className="flex min-h-0 flex-1 gap-1.5 px-1.5 pb-1.5">
        <aside
          aria-label="Primary"
          className={cn(
            "hidden shrink-0 flex-col justify-between pt-0.5 md:flex",
            railExpanded ? "w-[164px] pr-1" : "w-9 items-center"
          )}
        >
          <nav className={cn("flex flex-col gap-0.5", railExpanded ? "w-full" : "items-center")}>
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
                    "relative inline-flex items-center rounded-md text-xs font-medium transition-colors duration-150 cursor-pointer",
                    railExpanded ? "h-7 w-full justify-between px-2" : "size-8 justify-center",
                    active
                      ? "bg-selection text-foreground"
                      : "text-muted-foreground hover:bg-surface hover:text-foreground"
                  )}
                >
                  <span className="flex items-center gap-2">
                    <Icon
                      className={cn("size-4 shrink-0", active && "text-primary")}
                      strokeWidth={1.75}
                    />
                    {railExpanded && <span>{item.label}</span>}
                  </span>
                  {railExpanded && item.count !== undefined && overview?.db_exists && (
                    <span className="tabular-nums text-[11px] text-subtle-foreground">
                      {formatNumber(item.count)}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {railExpanded && (
            <div className="px-2 pb-1 text-[11px] text-subtle-foreground">Read-only</div>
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
            {route === "playground" && <PlaygroundView />}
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
