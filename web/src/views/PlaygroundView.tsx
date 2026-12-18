import { useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { Brain, Cpu, FileCode2, Loader2, Sparkles, Terminal, Upload, X } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ModelSelect, Select, type SelectOption } from "@/components/ui/dropdown";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  api,
  type PlaygroundResult,
  type PlaygroundStatus,
  type PlaygroundTokens,
} from "@/lib/api";
import {
  FALLBACK_PROVIDERS,
  toEffortOptions,
  toProviderOptions,
  useProviderModels,
} from "@/lib/providers";
import { cn, formatNumber } from "@/lib/utils";

const LANG_OPTIONS: SelectOption[] = [
  { value: "c", label: "C11", mono: true },
  { value: "cpp", label: "C++20", mono: true },
  { value: "rust", label: "Rust", mono: true },
  { value: "zig", label: "Zig 0.13", mono: true },
];

const ARCH_OPTIONS: SelectOption[] = [
  { value: "x86_64", label: "x86_64", mono: true },
  { value: "aarch64", label: "aarch64", mono: true },
];

const OPT_OPTIONS: SelectOption[] = [
  { value: "-O0", label: "-O0", mono: true },
  { value: "-O1", label: "-O1", mono: true },
  { value: "-Os", label: "-Os", mono: true },
  { value: "-O2", label: "-O2", mono: true },
  { value: "-O3", label: "-O3", mono: true },
];

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result ?? "");
      const idx = result.indexOf(",");
      resolve(idx >= 0 ? result.slice(idx + 1) : result);
    };
    reader.onerror = () => reject(new Error("Failed to read file"));
    reader.readAsDataURL(file);
  });
}

export function PlaygroundView() {
  const [status, setStatus] = useState<PlaygroundStatus | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [offsetText, setOffsetText] = useState("");
  const [lang, setLang] = useState("c");
  const [arch, setArch] = useState("x86_64");
  const [optLevel, setOptLevel] = useState("-O2");
  const [runLlm, setRunLlm] = useState(false);

  const [llmBackend, setLlmBackend] = useState("opencode_cli");
  const [llmModel, setLlmModel] = useState("opencode/deepseek-v4.1-flash-free");
  const [llmEffort, setLlmEffort] = useState("medium");
  const [llmBaseUrl, setLlmBaseUrl] = useState("");

  const [running, setRunning] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [stageMessage, setStageMessage] = useState("");
  const [activePhase, setActivePhase] = useState<"idle" | "ghidra" | "llm" | "done">("idle");
  const [activeTab, setActiveTab] = useState("pseudo");
  const [ghidraLogs, setGhidraLogs] = useState<string[]>([]);
  const [liveThinking, setLiveThinking] = useState("");
  const [liveOutput, setLiveOutput] = useState("");
  const [liveTokens, setLiveTokens] = useState<PlaygroundTokens | null>(null);
  const [liveCost, setLiveCost] = useState<number | null>(null);

  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PlaygroundResult | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const ghidraEndRef = useRef<HTMLDivElement | null>(null);
  const thinkingEndRef = useRef<HTMLDivElement | null>(null);
  const outputEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!running) return;
    const started = Date.now();
    setElapsedSec(0);
    const timer = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - started) / 1000));
    }, 250);
    return () => window.clearInterval(timer);
  }, [running]);

  useEffect(() => {
    ghidraEndRef.current?.scrollIntoView({ block: "end" });
  }, [ghidraLogs]);

  useEffect(() => {
    thinkingEndRef.current?.scrollIntoView({ block: "end" });
  }, [liveThinking]);

  useEffect(() => {
    outputEndRef.current?.scrollIntoView({ block: "end" });
  }, [liveOutput]);

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    api
      .playgroundStatus(controller.signal)
      .then((res) => {
        setStatus(res);
        setLlmBackend(res.default_backend);
        setLlmModel(res.default_model);
        setLlmEffort(res.default_effort);
      })
      .catch(() => setStatus(null));
    return () => controller.abort();
  }, []);

  const providers = useMemo(
    () => (status?.providers && status.providers.length > 0 ? status.providers : FALLBACK_PROVIDERS),
    [status?.providers]
  );
  const providerOptions = useMemo(() => toProviderOptions(providers), [providers]);
  const currentProvider = useMemo(
    () => providers.find((p) => p.id === llmBackend) ?? providers[0],
    [providers, llmBackend]
  );
  const {
    models: liveModels,
    loading: modelsLoading,
    error: modelsError,
    refresh: refreshModels,
  } = useProviderModels(llmBackend, llmBaseUrl, runLlm);
  const effortOptions = useMemo(
    () => toEffortOptions(status?.efforts ?? []),
    [status?.efforts]
  );

  function handleBackendChange(next: string) {
    setLlmBackend(next);
    const provider = providers.find((p) => p.id === next);
    if (provider?.default_model !== undefined) setLlmModel(provider.default_model);
    if (next === "openai_api" && !llmBaseUrl) {
      setLlmBaseUrl("http://host.docker.internal:11434/v1");
    } else if (next !== "openai_api") {
      setLlmBaseUrl("");
    }
  }

  function onFileChange(e: ChangeEvent<HTMLInputElement>) {
    const picked = e.target.files?.[0] ?? null;
    setFile(picked);
    setError(null);
  }

  function onDrop(e: DragEvent<HTMLLabelElement>) {
    e.preventDefault();
    setDragging(false);
    const picked = e.dataTransfer.files?.[0] ?? null;
    if (picked) {
      setFile(picked);
      setError(null);
    }
  }

  async function handleAnalyze() {
    if (!file) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setRunning(true);
    setError(null);
    setResult(null);
    setGhidraLogs([]);
    setLiveThinking("");
    setLiveOutput("");
    setLiveTokens(null);
    setLiveCost(null);
    setActivePhase("ghidra");
    setStageMessage(`Uploading ${file.name}...`);

    try {
      const content_b64 = await fileToBase64(file);
      const parsedOffset = offsetText.trim().startsWith("0x")
        ? Number.parseInt(offsetText.trim(), 16)
        : Number.parseInt(offsetText.trim() || "0", 10);

      await api.playgroundAnalyzeStream(
        {
          filename: file.name,
          content_b64,
          entry_offset: Number.isFinite(parsedOffset) && parsedOffset >= 0 ? parsedOffset : 0,
          source_lang: lang,
          arch,
          opt_level: optLevel,
          run_llm: runLlm,
          ...(runLlm
            ? {
                llm_backend: llmBackend,
                reconstructor_model: llmModel.trim() || undefined,
                reconstructor_reasoning_effort: llmEffort,
                llm_base_url: llmBaseUrl.trim() || undefined,
              }
            : {}),
        },
        (ev) => {
          if (ev.type === "stage") {
            setActivePhase(ev.stage);
            setStageMessage(ev.message);
            if (ev.stage === "llm") setActiveTab("stream");
          } else if (ev.type === "ghidra_log") {
            setGhidraLogs((prev) => [...prev.slice(-80), ev.line]);
          } else if (ev.type === "ghidra_done") {
            setResult(ev.result);
            setActiveTab(runLlm ? "stream" : "pseudo");
          } else if (ev.type === "llm_thinking") {
            setLiveThinking((prev) => prev + ev.delta);
          } else if (ev.type === "llm_text") {
            setLiveOutput((prev) => prev + ev.delta);
          } else if (ev.type === "llm_tokens") {
            if (ev.tokens) setLiveTokens(ev.tokens);
            if (ev.cost !== undefined && ev.cost !== null) setLiveCost(ev.cost);
          } else if (ev.type === "done") {
            setResult(ev.result);
            setActivePhase("done");
            if (ev.result.reconstructed_code) {
              setActiveTab("reconstructed");
            }
          } else if (ev.type === "error") {
            setError(ev.detail);
          }
        },
        controller.signal
      );
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      setError(err instanceof Error ? err.message : "Analysis failed");
    } finally {
      setRunning(false);
    }
  }

  function handleCancel() {
    abortRef.current?.abort();
    setRunning(false);
    setActivePhase("idle");
  }

  const showStreamTab = activePhase === "llm" || liveThinking.length > 0 || liveOutput.length > 0;

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col gap-2.5 lg:flex-row">
      {/* Left island: Upload & static analysis controls */}
      <section className="island flex min-h-0 w-full shrink-0 flex-col overflow-hidden lg:w-[420px]">
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-border px-4">
          <div className="flex items-center gap-2.5">
            <span className="flex size-7 items-center justify-center rounded-lg border border-primary/25 bg-primary-soft text-primary">
              <Cpu className="size-3.5" strokeWidth={2} />
            </span>
            <div>
              <h1 className="text-sm font-semibold leading-tight text-foreground">Playground</h1>
              <p className="text-[11px] text-subtle-foreground">
                Static headless decompilation &amp; live LLM stream
              </p>
            </div>
          </div>
          <Badge variant={status?.enabled ? "success" : "neutral"}>
            {status?.enabled ? "enabled" : "read-only"}
          </Badge>
        </header>

        <div className="code-scroll flex-1 space-y-4 overflow-y-auto p-4 text-sm">
          {status && !status.enabled && (
            <div className="rounded-lg border border-border bg-surface/60 p-3 text-xs leading-relaxed text-muted-foreground">
              {!status.pipeline_available ? (
                <>
                  The lightweight UI image does not include Ghidra. Run the UI inside{" "}
                  <code className="font-mono text-foreground">ghidra-re-dataset</code> with{" "}
                  <code className="font-mono text-foreground">--enable-playground</code>.
                </>
              ) : (
                <>
                  Playground is off by default. Enable it with{" "}
                  <code className="font-mono text-foreground">--enable-playground</code> or{" "}
                  <code className="font-mono text-foreground">
                    OPENDECOMPILE_ENABLE_PLAYGROUND=1
                  </code>
                  .
                </>
              )}
            </div>
          )}

          {/* Drag-and-drop binary upload */}
          <label
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            className={cn(
              "group relative flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-4 py-6 text-center transition-all duration-150",
              dragging
                ? "border-primary bg-primary-soft/50"
                : file
                  ? "border-border-strong bg-canvas/60 hover:border-primary/50"
                  : "border-border-strong bg-canvas/40 hover:border-primary/60 hover:bg-surface/60"
            )}
          >
            <span
              className={cn(
                "flex size-10 items-center justify-center rounded-xl border transition-colors",
                file
                  ? "border-primary/30 bg-primary-soft text-primary"
                  : "border-border bg-surface text-muted-foreground group-hover:text-foreground"
              )}
            >
              {file ? (
                <FileCode2 className="size-5" strokeWidth={1.75} />
              ) : (
                <Upload className="size-5" strokeWidth={1.75} />
              )}
            </span>
            <span className="max-w-full truncate font-mono text-xs font-medium text-foreground">
              {file ? file.name : "Drop binary here or click to browse"}
            </span>
            <span className="text-xs text-subtle-foreground">
              {file
                ? `${(file.size / 1024).toFixed(1)} KB · never executed`
                : ".exe, .dll, .so, .o, ELF (max 10 MB)"}
            </span>
            {file && !running && (
              <button
                type="button"
                onClick={(e) => {
                  e.preventDefault();
                  setFile(null);
                }}
                aria-label="Remove file"
                className="absolute right-2.5 top-2.5 rounded-md p-1 text-subtle-foreground hover:bg-surface-hover hover:text-foreground cursor-pointer"
              >
                <X className="size-3.5" />
              </button>
            )}
            <input
              type="file"
              accept=".exe,.dll,.so,.o,.elf,.bin"
              onChange={onFileChange}
              className="sr-only"
            />
          </label>

          {/* Binary metadata */}
          <div className="space-y-3 rounded-xl border border-border bg-canvas/45 p-3.5">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                Entry offset (optional)
              </label>
              <Input
                value={offsetText}
                onChange={(e) => setOffsetText(e.target.value)}
                placeholder="auto (or e.g. 0x1400)"
                className="font-mono"
              />
              <p className="mt-1 text-[11px] text-subtle-foreground">
                Leave blank to auto-detect <code className="font-mono">main</code> / PE/ELF entry
                point
              </p>
            </div>

            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Lang
                </label>
                <Select
                  value={lang}
                  onValueChange={setLang}
                  options={LANG_OPTIONS}
                  ariaLabel="Source language"
                  className="w-full"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Arch
                </label>
                <Select
                  value={arch}
                  onValueChange={setArch}
                  options={ARCH_OPTIONS}
                  ariaLabel="Architecture"
                  className="w-full"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Opt
                </label>
                <Select
                  value={optLevel}
                  onValueChange={setOptLevel}
                  options={OPT_OPTIONS}
                  ariaLabel="Optimization level"
                  className="w-full"
                />
              </div>
            </div>
          </div>

          {/* LLM reconstruction card */}
          <div className="rounded-xl border border-border bg-canvas/45 transition-colors">
            <div className="flex items-center justify-between gap-3 px-3.5 py-3">
              <div className="flex items-center gap-2.5">
                <Sparkles
                  className={cn(
                    "size-4 shrink-0",
                    runLlm ? "text-primary" : "text-subtle-foreground"
                  )}
                  strokeWidth={1.75}
                />
                <div>
                  <div className="text-sm font-medium text-foreground">LLM reconstruction</div>
                  <div className="text-xs text-subtle-foreground">
                    Stream live thinking &amp; clean source
                  </div>
                </div>
              </div>
              <Switch
                checked={runLlm}
                onCheckedChange={setRunLlm}
                ariaLabel="Reconstruct with LLM"
              />
            </div>

            {runLlm && (
              <div className="space-y-3 border-t border-border p-3.5">
                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                    Provider
                  </label>
                  <Select
                    value={llmBackend}
                    onValueChange={handleBackendChange}
                    options={providerOptions}
                    ariaLabel="LLM Provider"
                    className="w-full"
                    menuMinWidth={340}
                  />
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                    Model
                  </label>
                  <ModelSelect
                    value={llmModel}
                    onValueChange={setLlmModel}
                    models={liveModels}
                    loading={modelsLoading}
                    error={modelsError}
                    onRefresh={refreshModels}
                    providerLabel={currentProvider?.label}
                    ariaLabel="Reconstruction model"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                    Reasoning effort
                  </label>
                  <Select
                    value={llmEffort}
                    onValueChange={setLlmEffort}
                    options={effortOptions}
                    ariaLabel="Reasoning effort"
                    className="w-full"
                    menuMinWidth={260}
                  />
                </div>

                {llmBackend === "openai_api" && (
                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                      Base URL
                    </label>
                    <Input
                      value={llmBaseUrl}
                      onChange={(e) => setLlmBaseUrl(e.target.value)}
                      placeholder="http://host.docker.internal:11434/v1"
                      className="font-mono text-[13px]"
                    />
                  </div>
                )}
              </div>
            )}
          </div>

          {error && (
            <div className="code-scroll max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-destructive/30 bg-destructive-soft px-3.5 py-2.5 font-mono text-xs text-destructive">
              {error}
            </div>
          )}

          <div className="flex gap-2">
            <Button
              onClick={() => void handleAnalyze()}
              disabled={!file || running || status?.enabled === false}
              className="h-10 flex-1"
            >
              {running ? (
                <>
                  <Loader2 className="size-4 animate-spin" strokeWidth={2} />
                  {activePhase === "llm" ? `LLM streaming (${elapsedSec}s)` : `Ghidra (${elapsedSec}s)`}
                </>
              ) : (
                <>
                  <Cpu className="size-4" strokeWidth={1.75} />
                  Analyze binary
                </>
              )}
            </Button>
            {running && (
              <Button variant="secondary" onClick={handleCancel} className="h-10 px-3">
                Cancel
              </Button>
            )}
          </div>
        </div>
      </section>

      {/* Right island: Results & real-time LLM stream */}
      <section className="island flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        {running && !result ? (
          <div className="flex flex-1 flex-col items-center justify-center p-6">
            <div className="w-full max-w-2xl space-y-4 rounded-2xl border border-border bg-canvas/55 p-6 shadow-lg">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <span className="flex size-10 items-center justify-center rounded-xl border border-primary/30 bg-primary-soft text-primary">
                    <Loader2 className="size-5 animate-spin" strokeWidth={2} />
                  </span>
                  <div className="min-w-0">
                    <div className="truncate font-mono text-sm font-semibold text-foreground">
                      {file?.name ?? "binary"}
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {stageMessage || "Running Ghidra Headless..."}
                    </div>
                  </div>
                </div>
                <Badge variant="accent" className="font-mono">
                  {elapsedSec}s
                </Badge>
              </div>
              {ghidraLogs.length > 0 ? (
                <div className="code-scroll max-h-64 overflow-y-auto rounded-lg border border-border bg-surface/60 p-3 font-mono text-[11.5px] leading-relaxed text-secondary-foreground whitespace-pre-wrap break-all">
                  {ghidraLogs.join("\n")}
                  <div ref={ghidraEndRef} />
                </div>
              ) : (
                <div className="space-y-2 pt-1">
                  <Skeleton className="h-3.5 w-3/4" />
                  <Skeleton className="h-3.5 w-full" />
                  <Skeleton className="h-3.5 w-5/6" />
                </div>
              )}
            </div>
          </div>
        ) : !result ? (
          <EmptyState
            title="Bring your own binary"
            description="Drop any .exe, .dll, .so, or .o file on the left to inspect its stripped Ghidra pseudo-C, disassembly, and live LLM reconstruction."
          />
        ) : (
          <Tabs
            value={activeTab}
            onValueChange={setActiveTab}
            className="flex min-h-0 flex-1 flex-col"
          >
            <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
              <TabsList>
                {showStreamTab && (
                  <TabsTrigger value="stream">
                    <span className="inline-flex items-center gap-1.5">
                      {running && activePhase === "llm" && (
                        <span className="size-2 animate-pulse rounded-full bg-primary" />
                      )}
                      Live LLM
                    </span>
                  </TabsTrigger>
                )}
                <TabsTrigger value="pseudo">Ghidra pseudo-C</TabsTrigger>
                <TabsTrigger value="disasm">Disassembly</TabsTrigger>
                {result.reconstructed_code && (
                  <TabsTrigger value="reconstructed">Reconstructed</TabsTrigger>
                )}
                {result.reasoning_trace && <TabsTrigger value="reasoning">Reasoning</TabsTrigger>}
              </TabsList>
              <span className="truncate font-mono text-xs text-subtle-foreground">
                {result.filename} · {result.format}
                {result.entry_address ? ` · ${result.entry_address}` : ""} · {result.elapsed_seconds}s
                {result.reconstructor_model ? ` · ${result.reconstructor_model}` : ""}
              </span>
            </header>

            {showStreamTab && (
              <TabsContent value="stream" className="flex min-h-0 flex-1 flex-col overflow-hidden">
                <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border bg-surface/50 px-4 py-2 text-xs">
                  <div className="flex items-center gap-2">
                    {running && activePhase === "llm" ? (
                      <Loader2 className="size-3.5 animate-spin text-primary" />
                    ) : (
                      <Sparkles className="size-3.5 text-success" />
                    )}
                    <span className="font-mono text-foreground">{llmModel}</span>
                    <span className="text-subtle-foreground">
                      {running && activePhase === "llm"
                        ? `streaming (${elapsedSec}s)`
                        : "stream complete"}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] tabular-nums text-muted-foreground">
                    <span>thinking: {formatNumber(liveThinking.length)} chars</span>
                    <span>output: {formatNumber(liveOutput.length)} chars</span>
                    {liveTokens?.input != null && <span>in: {formatNumber(liveTokens.input)}</span>}
                    {liveTokens?.reasoning != null && (
                      <span>reasoning: {formatNumber(liveTokens.reasoning)}</span>
                    )}
                    {liveTokens?.output != null && (
                      <span>out: {formatNumber(liveTokens.output)}</span>
                    )}
                    {liveCost != null && <span>cost: ${liveCost.toFixed(4)}</span>}
                  </div>
                </div>

                <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-border xl:grid-cols-2 xl:divide-x xl:divide-y-0">
                  {/* Live Thinking / Reasoning pane */}
                  <div className="flex min-h-0 flex-col overflow-hidden">
                    <div className="flex h-9 shrink-0 items-center gap-2 border-b border-border bg-surface/40 px-3.5 text-xs font-medium text-muted-foreground">
                      <Brain className="size-3.5 text-primary" />
                      <span>Model Thinking (live stream)</span>
                    </div>
                    <div className="code-scroll min-h-0 flex-1 overflow-y-auto bg-canvas/55 p-4 text-[13px] leading-[1.65] text-secondary-foreground whitespace-pre-wrap">
                      {liveThinking ? (
                        <>
                          {liveThinking}
                          <div ref={thinkingEndRef} />
                        </>
                      ) : (
                        <span className="text-subtle-foreground">
                          {running
                            ? "Waiting for reasoning tokens from model (some models emit reasoning inside JSON `reasoning_trace` in the output stream)..."
                            : "No separate reasoning tokens emitted by this model."}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Live Output tokens pane */}
                  <div className="flex min-h-0 flex-col overflow-hidden">
                    <div className="flex h-9 shrink-0 items-center gap-2 border-b border-border bg-surface/40 px-3.5 text-xs font-medium text-muted-foreground">
                      <Terminal className="size-3.5 text-success" />
                      <span>Generated Output (live stream)</span>
                    </div>
                    <div className="code-scroll min-h-0 flex-1 overflow-y-auto bg-canvas/55 p-4 font-mono text-[12.5px] leading-[1.6] text-foreground whitespace-pre-wrap break-words">
                      {liveOutput ? (
                        <>
                          {liveOutput}
                          <div ref={outputEndRef} />
                        </>
                      ) : (
                        <span className="font-sans text-subtle-foreground">
                          {running ? "Waiting for output tokens..." : "No output recorded."}
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              </TabsContent>
            )}

            <TabsContent value="pseudo" className="flex min-h-0 flex-1 flex-col">
              <CodeBlock label="Decompiled pseudo-C" code={result.decompiled_c} language="c" />
            </TabsContent>
            <TabsContent value="disasm" className="flex min-h-0 flex-1 flex-col">
              <CodeBlock
                label="Disassembly"
                code={result.disassembly}
                language={arch === "aarch64" ? "armasm" : "x86asm"}
              />
            </TabsContent>
            {result.reconstructed_code && (
              <TabsContent value="reconstructed" className="flex min-h-0 flex-1 flex-col">
                <CodeBlock
                  label={`LLM reconstructed source${result.reconstructor_model ? ` (${result.reconstructor_model})` : ""}`}
                  code={result.reconstructed_code}
                  language={lang}
                />
              </TabsContent>
            )}
            {result.reasoning_trace && (
              <TabsContent
                value="reasoning"
                className="code-scroll min-h-0 flex-1 overflow-y-auto bg-canvas/55 p-6"
              >
                <div className="max-w-[76ch] whitespace-pre-wrap text-sm leading-[1.75] text-foreground">
                  {result.reasoning_trace}
                </div>
              </TabsContent>
            )}
          </Tabs>
        )}
      </section>
    </div>
  );
}
