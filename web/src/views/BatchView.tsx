import { useEffect, useMemo, useState } from "react";
import {
  Check,
  Copy,
  Cpu,
  Download,
  FileArchive,
  Layers,
  Loader2,
  Play,
  SlidersHorizontal,
  Sparkles,
  Square,
  Terminal,
  Zap,
} from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ModelSelect, Select } from "@/components/ui/dropdown";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  api,
  type ActiveBatchRun,
  type BatchConfig,
  type ExportSummary,
  type RenderedBatchConfig,
  type RunnerStatus,
} from "@/lib/api";
import {
  FALLBACK_PROVIDERS,
  toEffortOptions,
  toProviderOptions,
  useProviderModels,
} from "@/lib/providers";
import { cn, formatNumber } from "@/lib/utils";

const ALL_LANGS = ["c", "cpp", "rust", "zig"];
const ALL_ARCHS = ["x86_64", "aarch64"];
const ALL_OPTS = ["-O0", "-O1", "-Os", "-O2", "-O3"];
const ALL_DOMAINS = [
  "binary_parser",
  "data_structures",
  "crypto",
  "math_dsp",
  "state_machine",
  "compression",
  "graph_algorithms",
  "network_protocols",
  "file_formats",
  "emulators_vms",
  "os_internals",
  "obfuscated_control_flow",
];
const ALL_EFFORTS = ["none", "low", "medium", "high", "xhigh", "max"];

const DEFAULT_CONFIG: BatchConfig = {
  llm_backend: "opencode_cli",
  generator_model: "opencode/deepseek-v4.1-flash-free",
  reconstructor_model: "opencode/deepseek-v4.1-flash-free",
  generator_reasoning_effort: "low",
  reconstructor_reasoning_effort: "medium",
  llm_base_url: "",
  num_samples: 20000,
  start_index: 0,
  langs: [...ALL_LANGS],
  archs: [...ALL_ARCHS],
  opt_levels: [...ALL_OPTS],
  domains: [...ALL_DOMAINS],
  abi_kind: "multi_fn_callgraph",
  decompiler_backend: "ghidra",
  llm_workers: 12,
  cpu_workers: 3,
  min_free_disk_gb: 5.0,
  export_every: 250,
  output_dir: "output_v2",
  retry_failed: false,
  enable_obfuscation: false,
};

interface QuickPreset {
  id: string;
  label: string;
  tag?: string;
  patch: Partial<BatchConfig>;
}

const QUICK_PRESETS: QuickPreset[] = [
  {
    id: "opencode-free",
    label: "OpenCode Free",
    tag: "free",
    patch: {
      llm_backend: "opencode_cli",
      generator_model: "opencode/deepseek-v4.1-flash-free",
      reconstructor_model: "opencode/deepseek-v4.1-flash-free",
      generator_reasoning_effort: "low",
      reconstructor_reasoning_effort: "medium",
      llm_base_url: "",
      llm_workers: 10,
      cpu_workers: 3,
    },
  },
  {
    id: "openrouter-20k",
    label: "OpenRouter 20k",
    patch: {
      llm_backend: "openrouter",
      generator_model: "qwen/qwen3-coder",
      reconstructor_model: "qwen/qwen3-coder",
      generator_reasoning_effort: "low",
      reconstructor_reasoning_effort: "medium",
      llm_base_url: "",
      num_samples: 20000,
      llm_workers: 20,
      cpu_workers: 3,
    },
  },
  {
    id: "codex-luna",
    label: "Codex Luna",
    patch: {
      llm_backend: "codex_cli",
      generator_model: "gpt-6-luna",
      reconstructor_model: "gpt-6-luna",
      generator_reasoning_effort: "low",
      reconstructor_reasoning_effort: "medium",
      llm_base_url: "",
      llm_workers: 16,
      cpu_workers: 3,
    },
  },
  {
    id: "ollama-local",
    label: "Local Ollama",
    patch: {
      llm_backend: "openai_api",
      llm_base_url: "http://host.docker.internal:11434/v1",
      generator_model: "qwen2.5-coder:14b",
      reconstructor_model: "qwen2.5-coder:14b",
      generator_reasoning_effort: "none",
      reconstructor_reasoning_effort: "none",
      llm_workers: 2,
      cpu_workers: 2,
    },
  },
  {
    id: "smoke",
    label: "Smoke (20)",
    patch: {
      num_samples: 20,
      export_every: 0,
      langs: ["c", "cpp"],
      archs: ["x86_64"],
      opt_levels: ["-O2"],
    },
  },
];

function toggleValue(list: string[], value: string): string[] {
  if (list.includes(value)) {
    return list.length > 1 ? list.filter((v) => v !== value) : list;
  }
  return [...list, value];
}

function SectionHeading({
  icon: Icon,
  title,
  right,
}: {
  icon: typeof Sparkles;
  title: string;
  right?: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
        <Icon className="size-3.5 text-primary/85" strokeWidth={2} />
        <span>{title}</span>
      </div>
      {right}
    </div>
  );
}

export function BatchView() {
  const [status, setStatus] = useState<RunnerStatus | null>(null);
  const [config, setConfig] = useState<BatchConfig>(DEFAULT_CONFIG);
  const [activePreset, setActivePreset] = useState<string>("opencode-free");
  const [rendered, setRendered] = useState<RenderedBatchConfig | null>(null);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportResult, setExportResult] = useState<ExportSummary | null>(null);
  const [activeRun, setActiveRun] = useState<ActiveBatchRun | null>(null);
  const [copiedTab, setCopiedTab] = useState<string | null>(null);
  const [outputTab, setOutputTab] = useState<"powershell" | "cli" | "docker" | "toml" | "logs">(
    "powershell"
  );

  useEffect(() => {
    const controller = new AbortController();
    api
      .runnerStatus(controller.signal)
      .then((res) => {
        setStatus(res);
        setActiveRun(res.active_run);
        if (res.active_run?.running) setOutputTab("logs");
      })
      .catch(() => setStatus(null));
    return () => controller.abort();
  }, []);

  // Poll runner logs while a batch subprocess is running
  useEffect(() => {
    if (!activeRun?.running) return;
    const timer = window.setInterval(() => {
      void api
        .runnerStatus()
        .then((res) => {
          setStatus(res);
          setActiveRun(res.active_run);
        })
        .catch(() => {
          // ignore transient poll failure
        });
    }, 2000);
    return () => window.clearInterval(timer);
  }, [activeRun?.running]);

  // Debounced live command & TOML rendering
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void api
        .runnerRender(config)
        .then((res) => {
          setRendered(res);
          setRenderError(null);
        })
        .catch((err: unknown) => {
          setRenderError(err instanceof Error ? err.message : "Invalid configuration");
        });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [config]);

  const providers = useMemo(
    () => (status?.providers && status.providers.length > 0 ? status.providers : FALLBACK_PROVIDERS),
    [status?.providers]
  );
  const providerOptions = useMemo(() => toProviderOptions(providers), [providers]);
  const currentProvider = useMemo(
    () => providers.find((p) => p.id === config.llm_backend) ?? providers[0],
    [providers, config.llm_backend]
  );
  const {
    models: liveModels,
    loading: modelsLoading,
    error: modelsError,
    refresh: refreshModels,
  } = useProviderModels(config.llm_backend, config.llm_base_url, true);
  const effortOptions = useMemo(
    () => toEffortOptions(status?.options.efforts ?? ALL_EFFORTS),
    [status?.options.efforts]
  );

  const langs = status?.options.langs ?? ALL_LANGS;
  const archs = status?.options.archs ?? ALL_ARCHS;
  const opts = status?.options.opt_levels ?? ALL_OPTS;
  const domains = status?.options.domains ?? ALL_DOMAINS;
  const decompilers = status?.options.decompilers ?? ["ghidra", "radare2", "angr"];
  const abiKinds = status?.options.abi_kinds ?? ["multi_fn_callgraph", "buffer", "io_vtable"];

  const decompilerOptions = useMemo(
    () =>
      decompilers.map((d) => ({
        value: d,
        label: d,
        description:
          d === "ghidra"
            ? "Default · 11.2.1 headless"
            : d === "radare2"
              ? "Fast experimental backend"
              : "Symbolic / angr backend",
        mono: true,
      })),
    [decompilers]
  );

  const abiOptions = useMemo(
    () =>
      abiKinds.map((a) => ({
        value: a,
        label: a,
        description:
          a === "multi_fn_callgraph"
            ? "Default · noinline helper call graphs"
            : a === "buffer"
              ? "Single-function buffer contract"
              : "Indirect vtable callback contract",
        mono: true,
      })),
    [abiKinds]
  );

  function update<K extends keyof BatchConfig>(key: K, value: BatchConfig[K]) {
    setActivePreset("");
    setConfig((prev) => ({ ...prev, [key]: value }));
  }

  function applyPreset(preset: QuickPreset) {
    setActivePreset(preset.id);
    setConfig((prev) => ({ ...prev, ...preset.patch }));
  }

  function handleBackendChange(nextBackend: string) {
    const provider = providers.find((p) => p.id === nextBackend);
    setActivePreset("");
    setConfig((prev) => ({
      ...prev,
      llm_backend: nextBackend,
      generator_model: provider?.default_model ?? prev.generator_model,
      reconstructor_model: provider?.default_model ?? prev.reconstructor_model,
      llm_base_url:
        nextBackend === "openai_api" && !prev.llm_base_url
          ? "http://host.docker.internal:11434/v1"
          : nextBackend !== "openai_api"
            ? ""
            : prev.llm_base_url,
    }));
  }

  async function handleStart() {
    setBusy(true);
    setActionError(null);
    try {
      const run = await api.runnerStart(config);
      setActiveRun(run);
      setOutputTab("logs");
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to start batch");
    } finally {
      setBusy(false);
    }
  }

  async function handleStop() {
    setBusy(true);
    setActionError(null);
    try {
      await api.runnerStop();
      const res = await api.runnerStatus();
      setStatus(res);
      setActiveRun(res.active_run);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to stop batch");
    } finally {
      setBusy(false);
    }
  }

  async function handleExport() {
    setExporting(true);
    setActionError(null);
    setExportResult(null);
    try {
      const summary = await api.exportParquet();
      setExportResult(summary);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Export failed");
    } finally {
      setExporting(false);
    }
  }

  function copyCurrent(tab: "powershell" | "cli" | "docker" | "toml") {
    const text = rendered?.[tab];
    if (!text) return;
    void navigator.clipboard?.writeText(text).then(() => {
      setCopiedTab(tab);
      window.setTimeout(() => setCopiedTab(null), 1600);
    });
  }

  function downloadToml() {
    if (!rendered?.toml) return;
    const blob = new Blob([rendered.toml], { type: "application/toml" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `opendecompile_${config.llm_backend}_${config.num_samples}.toml`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const variantsPerSource = config.archs.length * config.opt_levels.length;
  const estSources = Math.max(1, Math.ceil(config.num_samples / Math.max(1, variantsPerSource)));
  const sameModel = config.generator_model === config.reconstructor_model;

  return (
    <div className="code-scroll flex h-full min-h-0 min-w-0 flex-1 flex-col gap-2.5 overflow-y-auto lg:flex-row lg:overflow-hidden">
      {/* Left island: Batch configurator */}
      <section className="island flex min-h-[420px] w-full shrink-0 flex-col overflow-hidden lg:min-h-0 lg:w-[440px] xl:w-[500px] 2xl:w-[540px]">
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-border px-4">
          <div className="flex items-center gap-2.5">
            <span className="flex size-7 items-center justify-center rounded-lg border border-primary/25 bg-primary-soft text-primary">
              <SlidersHorizontal className="size-3.5" strokeWidth={2} />
            </span>
            <div>
              <h1 className="text-sm font-semibold leading-tight text-foreground">
                Batch Config &amp; Runner
              </h1>
              <p className="text-[11px] text-subtle-foreground">
                Configure provider, models, matrix &amp; concurrency
              </p>
            </div>
          </div>
          <Badge variant={activeRun?.running ? "accent" : status?.enabled ? "success" : "neutral"}>
            {activeRun?.running ? "running" : status?.enabled ? "ready to run" : "config builder"}
          </Badge>
        </header>

        <div className="code-scroll min-h-0 flex-1 space-y-5 overflow-y-auto p-4">
          {/* Quick presets */}
          <div className="space-y-2">
            <SectionHeading icon={Zap} title="Quick presets" />
            <div className="flex flex-wrap gap-1.5">
              {QUICK_PRESETS.map((preset) => {
                const isActive = activePreset === preset.id;
                return (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => applyPreset(preset)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-all duration-150 cursor-pointer",
                      isActive
                        ? "border-primary/60 bg-primary-soft text-foreground shadow-[0_0_0_1px_rgba(252,89,8,0.18)]"
                        : "border-border bg-surface text-secondary-foreground hover:border-border-strong hover:bg-surface-hover hover:text-foreground"
                    )}
                  >
                    {preset.label}
                    {preset.tag && (
                      <span className="rounded bg-success-soft px-1 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-success">
                        {preset.tag}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Provider & Models card */}
          <div className="space-y-3.5 rounded-xl border border-border bg-canvas/45 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.02)]">
            <SectionHeading
              icon={Sparkles}
              title="Provider & Models"
              right={
                !sameModel && (
                  <button
                    type="button"
                    onClick={() => update("reconstructor_model", config.generator_model)}
                    className="text-xs text-primary hover:underline cursor-pointer"
                  >
                    Sync reconstructor
                  </button>
                )
              }
            />

            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                LLM Provider
              </label>
              <Select
                value={config.llm_backend}
                onValueChange={handleBackendChange}
                options={providerOptions}
                ariaLabel="LLM Provider"
                className="w-full"
                menuMinWidth={360}
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_140px]">
              <div className="min-w-0">
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Generator model
                </label>
                <ModelSelect
                  value={config.generator_model}
                  onValueChange={(val) => update("generator_model", val)}
                  models={liveModels}
                  loading={modelsLoading}
                  error={modelsError}
                  onRefresh={refreshModels}
                  providerLabel={currentProvider?.label}
                  ariaLabel="Generator model"
                />
              </div>
              <div className="min-w-0">
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Effort
                </label>
                <Select
                  value={config.generator_reasoning_effort}
                  onValueChange={(val) => update("generator_reasoning_effort", val)}
                  options={effortOptions}
                  ariaLabel="Generator reasoning effort"
                  className="w-full"
                  menuMinWidth={240}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_140px]">
              <div className="min-w-0">
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Reconstructor model
                </label>
                <ModelSelect
                  value={config.reconstructor_model}
                  onValueChange={(val) => update("reconstructor_model", val)}
                  models={liveModels}
                  loading={modelsLoading}
                  error={modelsError}
                  onRefresh={refreshModels}
                  providerLabel={currentProvider?.label}
                  ariaLabel="Reconstructor model"
                />
              </div>
              <div className="min-w-0">
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Effort
                </label>
                <Select
                  value={config.reconstructor_reasoning_effort}
                  onValueChange={(val) => update("reconstructor_reasoning_effort", val)}
                  options={effortOptions}
                  ariaLabel="Reconstructor reasoning effort"
                  className="w-full"
                  menuMinWidth={240}
                />
              </div>
            </div>

            {config.llm_backend === "openai_api" && (
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Base URL
                </label>
                <Input
                  value={config.llm_base_url}
                  onChange={(e) => update("llm_base_url", e.target.value)}
                  placeholder="http://host.docker.internal:11434/v1"
                  className="font-mono text-[13px]"
                />
              </div>
            )}
          </div>

          {/* Volume & Output */}
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                Num samples
              </label>
              <Input
                type="number"
                min={1}
                max={500000}
                value={config.num_samples}
                onChange={(e) =>
                  update("num_samples", Math.max(1, Number.parseInt(e.target.value || "1", 10)))
                }
                className="font-mono"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                Start index
              </label>
              <Input
                type="number"
                min={0}
                value={config.start_index}
                onChange={(e) =>
                  update("start_index", Math.max(0, Number.parseInt(e.target.value || "0", 10)))
                }
                className="font-mono"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                Output dir
              </label>
              <Input
                value={config.output_dir}
                onChange={(e) => update("output_dir", e.target.value)}
                placeholder="output_v2"
                className="font-mono"
              />
            </div>
          </div>

          {/* Compilation matrix */}
          <div className="space-y-3.5 rounded-xl border border-border bg-canvas/45 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.02)]">
            <SectionHeading icon={Layers} title="Compilation Matrix" />

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <span className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Languages
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {langs.map((item) => {
                    const active = config.langs.includes(item);
                    return (
                      <button
                        key={item}
                        type="button"
                        onClick={() => update("langs", toggleValue(config.langs, item))}
                        className={cn(
                          "rounded-lg border px-3 py-1.5 font-mono text-xs font-medium transition-all duration-100 cursor-pointer",
                          active
                            ? "border-primary/50 bg-primary-soft text-primary shadow-[0_0_0_1px_rgba(252,89,8,0.12)]"
                            : "border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground"
                        )}
                      >
                        {item}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <span className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Architectures
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {archs.map((item) => {
                    const active = config.archs.includes(item);
                    return (
                      <button
                        key={item}
                        type="button"
                        onClick={() => update("archs", toggleValue(config.archs, item))}
                        className={cn(
                          "rounded-lg border px-3 py-1.5 font-mono text-xs font-medium transition-all duration-100 cursor-pointer",
                          active
                            ? "border-primary/50 bg-primary-soft text-primary shadow-[0_0_0_1px_rgba(252,89,8,0.12)]"
                            : "border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground"
                        )}
                      >
                        {item}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            <div>
              <span className="mb-1.5 block text-xs font-medium text-muted-foreground">
                Optimization levels
              </span>
              <div className="flex flex-wrap gap-1.5">
                {opts.map((item) => {
                  const active = config.opt_levels.includes(item);
                  return (
                    <button
                      key={item}
                      type="button"
                      onClick={() => update("opt_levels", toggleValue(config.opt_levels, item))}
                      className={cn(
                        "rounded-lg border px-3 py-1.5 font-mono text-xs font-medium transition-all duration-100 cursor-pointer",
                        active
                          ? "border-primary/50 bg-primary-soft text-primary shadow-[0_0_0_1px_rgba(252,89,8,0.12)]"
                          : "border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground"
                      )}
                    >
                      {item}
                    </button>
                  );
                })}
              </div>
            </div>

            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="text-xs font-medium text-muted-foreground">
                  Domains ({config.domains.length}/{domains.length})
                </span>
                {config.domains.length < domains.length && (
                  <button
                    type="button"
                    onClick={() => update("domains", [...domains])}
                    className="text-xs text-primary hover:underline cursor-pointer"
                  >
                    Select all
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {domains.map((item) => {
                  const active = config.domains.includes(item);
                  return (
                    <button
                      key={item}
                      type="button"
                      onClick={() => update("domains", toggleValue(config.domains, item))}
                      className={cn(
                        "rounded-md border px-2.5 py-1 text-xs transition-colors cursor-pointer",
                        active
                          ? "border-border-strong bg-selection text-foreground"
                          : "border-border bg-surface/40 text-subtle-foreground hover:text-foreground"
                      )}
                    >
                      {item}
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Workers & pipeline flags */}
          <div className="space-y-3.5 rounded-xl border border-border bg-canvas/45 p-4 shadow-[inset_0_1px_0_rgba(255,255,255,0.02)]">
            <SectionHeading icon={Cpu} title="Workers & Safety" />

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  LLM workers
                </label>
                <Input
                  type="number"
                  min={1}
                  max={64}
                  value={config.llm_workers}
                  onChange={(e) =>
                    update("llm_workers", Math.max(1, Number.parseInt(e.target.value || "1", 10)))
                  }
                  className="font-mono"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  CPU workers
                </label>
                <Input
                  type="number"
                  min={1}
                  max={16}
                  value={config.cpu_workers}
                  onChange={(e) =>
                    update("cpu_workers", Math.max(1, Number.parseInt(e.target.value || "1", 10)))
                  }
                  className="font-mono"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Min disk (GB)
                </label>
                <Input
                  type="number"
                  min={1}
                  step={0.5}
                  value={config.min_free_disk_gb}
                  onChange={(e) =>
                    update(
                      "min_free_disk_gb",
                      Math.max(1, Number.parseFloat(e.target.value || "5"))
                    )
                  }
                  className="font-mono"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Export every
                </label>
                <Input
                  type="number"
                  min={0}
                  value={config.export_every}
                  onChange={(e) =>
                    update("export_every", Math.max(0, Number.parseInt(e.target.value || "0", 10)))
                  }
                  className="font-mono"
                />
              </div>
            </div>

            {config.cpu_workers > 4 && (
              <div className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
                {config.cpu_workers} CPU workers can exhaust the 8 GB container RAM (Ghidra JVMs)
                and trigger OOM (exit -9). Recommended: 2–3.
              </div>
            )}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Decompiler
                </label>
                <Select
                  value={config.decompiler_backend}
                  onValueChange={(val) => update("decompiler_backend", val)}
                  options={decompilerOptions}
                  ariaLabel="Decompiler backend"
                  className="w-full"
                  menuMinWidth={240}
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  ABI kind
                </label>
                <Select
                  value={config.abi_kind}
                  onValueChange={(val) => update("abi_kind", val)}
                  options={abiOptions}
                  ariaLabel="ABI kind"
                  className="w-full"
                  menuMinWidth={260}
                />
              </div>
            </div>

            <div className="divide-y divide-border rounded-lg border border-border bg-surface/50">
              <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
                <div>
                  <div className="text-sm font-medium text-foreground">Retry failed jobs</div>
                  <div className="text-xs text-subtle-foreground">
                    Re-queue previously failed rows in checkpoints.sqlite3
                  </div>
                </div>
                <Switch
                  checked={config.retry_failed}
                  onCheckedChange={(v) => update("retry_failed", v)}
                  ariaLabel="Retry failed jobs"
                />
              </div>
              <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
                <div>
                  <div className="text-sm font-medium text-foreground">
                    Opaque-predicate obfuscation
                  </div>
                  <div className="text-xs text-subtle-foreground">
                    Inject deterministic C/C++ opaque predicates before compilation
                  </div>
                </div>
                <Switch
                  checked={config.enable_obfuscation}
                  onCheckedChange={(v) => update("enable_obfuscation", v)}
                  ariaLabel="Opaque-predicate obfuscation"
                />
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Right island: Summary, launcher actions & rendered commands */}
      <section className="island flex min-h-[420px] min-w-0 flex-1 flex-col overflow-hidden lg:min-h-0">
        <div className="shrink-0 space-y-4 border-b border-border p-4">
          <div className="grid grid-cols-3 gap-3">
            <div className="rounded-xl border border-border bg-canvas/50 px-4 py-3">
              <div className="text-xs text-subtle-foreground">Target jobs</div>
              <div className="mt-1 font-mono text-xl font-semibold tabular-nums text-foreground">
                {formatNumber(config.num_samples)}
              </div>
            </div>
            <div className="rounded-xl border border-border bg-canvas/50 px-4 py-3">
              <div className="text-xs text-subtle-foreground">Est. unique sources</div>
              <div className="mt-1 font-mono text-xl font-semibold tabular-nums text-foreground">
                ~{formatNumber(estSources)}
              </div>
            </div>
            <div className="rounded-xl border border-border bg-canvas/50 px-4 py-3">
              <div className="text-xs text-subtle-foreground">Matrix</div>
              <div className="mt-1 font-mono text-base font-semibold text-foreground">
                {config.langs.length}L × {config.archs.length}A × {config.opt_levels.length}O
              </div>
              <div className="text-[11px] text-subtle-foreground">
                {variantsPerSource} variants / source
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {activeRun?.running ? (
              <Button variant="secondary" onClick={() => void handleStop()} disabled={busy}>
                <Square className="size-3.5 fill-destructive text-destructive" />
                Stop batch (PID {activeRun.pid})
              </Button>
            ) : (
              <Button
                onClick={() => void handleStart()}
                disabled={busy || !status?.enabled || Boolean(renderError)}
              >
                <Play className="size-3.5 fill-current" />
                {busy ? "Starting..." : "Start batch"}
              </Button>
            )}
            <Button
              variant="secondary"
              onClick={() => copyCurrent(outputTab === "logs" ? "powershell" : outputTab)}
              disabled={!rendered}
            >
              {copiedTab ? (
                <>
                  <Check className="size-3.5 text-success" />
                  Copied
                </>
              ) : (
                <>
                  <Copy className="size-3.5" />
                  Copy command
                </>
              )}
            </Button>
            <Button variant="outline" onClick={downloadToml} disabled={!rendered}>
              <Download className="size-3.5" />
              Download .toml
            </Button>
            <Button
              variant="secondary"
              onClick={() => void handleExport()}
              disabled={exporting || !status?.pipeline_available}
            >
              {exporting ? (
                <>
                  <Loader2 className="size-3.5 animate-spin" />
                  Exporting...
                </>
              ) : (
                <>
                  <FileArchive className="size-3.5 text-primary" />
                  Export Parquet
                </>
              )}
            </Button>
            {activeRun && !activeRun.running && (
              <Badge variant={activeRun.exit_code === 0 ? "success" : "destructive"}>
                last exit: {activeRun.exit_code ?? "?"}
              </Badge>
            )}
          </div>

          {exportResult && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-success/30 bg-success-soft px-3.5 py-2 text-xs text-success">
              <span>
                Exported {formatNumber(exportResult.deduplicated_records)} unique records (
                {formatNumber(exportResult.train_count)} train /{" "}
                {formatNumber(exportResult.test_count)} test)
                {exportResult.updated_cards && exportResult.updated_cards.length > 0
                  ? " · README card updated"
                  : ""}
              </span>
              <span className="font-mono text-[11px] opacity-90">
                {exportResult.train_parquet}
              </span>
            </div>
          )}

          {status && !status.enabled && (
            <div className="flex items-start gap-2.5 rounded-lg border border-border bg-surface/60 px-3.5 py-2.5 text-xs leading-relaxed text-muted-foreground">
              <Terminal className="mt-0.5 size-4 shrink-0 text-subtle-foreground" />
              <span>
                Direct launch requires the full pipeline container with{" "}
                <code className="font-mono text-foreground">--enable-runner</code>. Copy the command
                or TOML below to run manually.
              </span>
            </div>
          )}

          {(renderError || actionError) && (
            <div className="rounded-lg border border-destructive/30 bg-destructive-soft px-3.5 py-2.5 text-xs text-destructive">
              {actionError ?? renderError}
            </div>
          )}
        </div>

        <Tabs
          value={outputTab}
          onValueChange={(v) =>
            setOutputTab(v as "powershell" | "cli" | "docker" | "toml" | "logs")
          }
          className="flex min-h-0 flex-1 flex-col"
        >
          <header className="flex h-12 shrink-0 items-center justify-between overflow-x-auto border-b border-border px-4">
            <TabsList>
              <TabsTrigger value="powershell">PowerShell (Docker)</TabsTrigger>
              <TabsTrigger value="cli">CLI</TabsTrigger>
              <TabsTrigger value="docker">Docker</TabsTrigger>
              <TabsTrigger value="toml">TOML Config</TabsTrigger>
              {activeRun && (
                <TabsTrigger value="logs">
                  <span className="inline-flex items-center gap-1.5">
                    Live Logs
                    {activeRun.running ? (
                      <span className="size-2 animate-pulse rounded-full bg-primary" />
                    ) : (
                      <span className="font-mono text-xs text-subtle-foreground">
                        ({activeRun.exit_code ?? 0})
                      </span>
                    )}
                  </span>
                </TabsTrigger>
              )}
            </TabsList>
          </header>

          <TabsContent value="powershell" className="flex min-h-0 flex-1 flex-col">
            <CodeBlock
              label="Windows PowerShell command"
              code={rendered?.powershell ?? ""}
              wrap
              showLineNumbers={false}
            />
          </TabsContent>
          <TabsContent value="cli" className="flex min-h-0 flex-1 flex-col">
            <CodeBlock
              label="Python CLI command"
              code={rendered?.cli ?? ""}
              wrap
              showLineNumbers={false}
            />
          </TabsContent>
          <TabsContent value="docker" className="flex min-h-0 flex-1 flex-col">
            <CodeBlock
              label="Docker command"
              code={rendered?.docker ?? ""}
              wrap
              showLineNumbers={false}
            />
          </TabsContent>
          <TabsContent value="toml" className="flex min-h-0 flex-1 flex-col">
            <CodeBlock label="Generated config TOML" code={rendered?.toml ?? ""} showLineNumbers />
          </TabsContent>
          {activeRun && (
            <TabsContent value="logs" className="flex min-h-0 flex-1 flex-col">
              <CodeBlock
                label={`Subprocess PID ${activeRun.pid} · ${activeRun.running ? "running" : `exited (${activeRun.exit_code})`}`}
                code={activeRun.log_tail.join("\n") || "Waiting for output..."}
                showLineNumbers={false}
                wrap
              />
            </TabsContent>
          )}
        </Tabs>
      </section>
    </div>
  );
}
