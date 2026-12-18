import { useEffect, useMemo, useState, type ChangeEvent, type DragEvent } from "react";
import { CheckCircle2, Cpu, FileCode2, Loader2, Sparkles, Upload, X } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ModelSelect, Select, type SelectOption } from "@/components/ui/dropdown";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, type PlaygroundResult, type PlaygroundStatus } from "@/lib/api";
import {
  FALLBACK_PROVIDERS,
  toEffortOptions,
  toProviderOptions,
  useProviderModels,
} from "@/lib/providers";
import { cn } from "@/lib/utils";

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
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PlaygroundResult | null>(null);

  useEffect(() => {
    if (!running) {
      setElapsedSec(0);
      return;
    }
    const started = Date.now();
    const timer = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - started) / 1000));
    }, 250);
    return () => window.clearInterval(timer);
  }, [running]);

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
    if (provider?.default_model) setLlmModel(provider.default_model);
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
    setRunning(true);
    setError(null);
    try {
      const content_b64 = await fileToBase64(file);
      const parsedOffset = offsetText.trim().startsWith("0x")
        ? Number.parseInt(offsetText.trim(), 16)
        : Number.parseInt(offsetText.trim() || "0", 10);
      const res = await api.playgroundAnalyze({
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
      });
      setResult(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Analysis failed");
    } finally {
      setRunning(false);
    }
  }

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
                Static headless decompilation &amp; reconstruction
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
              "group relative flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-4 py-7 text-center transition-all duration-150",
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
            {file && (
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
                  className={cn("size-4 shrink-0", runLlm ? "text-primary" : "text-subtle-foreground")}
                  strokeWidth={1.75}
                />
                <div>
                  <div className="text-sm font-medium text-foreground">LLM reconstruction</div>
                  <div className="text-xs text-subtle-foreground">
                    Generate reasoning trace &amp; clean source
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

          <Button
            onClick={() => void handleAnalyze()}
            disabled={!file || running || status?.enabled === false}
            className="h-10 w-full"
          >
            {running ? (
              <>
                <Loader2 className="size-4 animate-spin" strokeWidth={2} />
                Analyzing ({elapsedSec}s)...
              </>
            ) : (
              <>
                <Cpu className="size-4" strokeWidth={1.75} />
                Analyze binary
              </>
            )}
          </Button>
        </div>
      </section>

      {/* Right island: Results */}
      <section className="island flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        {running ? (
          <div className="flex flex-1 flex-col items-center justify-center p-8">
            <div className="w-full max-w-md space-y-5 rounded-2xl border border-border bg-canvas/55 p-6 shadow-lg">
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
                      Running static Ghidra analysis{runLlm ? ` + ${llmModel}` : ""}
                    </div>
                  </div>
                </div>
                <Badge variant="accent" className="font-mono">
                  {elapsedSec}s
                </Badge>
              </div>

              <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface">
                <div
                  className="h-full rounded-full bg-primary transition-all duration-300"
                  style={{
                    width: `${Math.min(92, Math.max(10, elapsedSec * (runLlm ? 2 : 3)))}%`,
                  }}
                />
              </div>

              <div className="space-y-2.5 text-xs">
                {[
                  { label: "Upload & binary format check", activeAt: 0, doneAt: 1 },
                  { label: "Ghidra Headless import & auto-analysis", activeAt: 1, doneAt: 32 },
                  {
                    label: "Decompiling entry function & callees",
                    activeAt: 32,
                    doneAt: runLlm ? 45 : 999,
                  },
                  ...(runLlm
                    ? [
                        {
                          label: `LLM reconstruction (${llmModel})`,
                          activeAt: 45,
                          doneAt: 999,
                        },
                      ]
                    : []),
                ].map((step) => {
                  const isDone = elapsedSec >= step.doneAt;
                  const isActive = !isDone && elapsedSec >= step.activeAt;
                  return (
                    <div key={step.label} className="flex items-center gap-2.5">
                      {isDone ? (
                        <CheckCircle2 className="size-4 shrink-0 text-success" strokeWidth={2} />
                      ) : isActive ? (
                        <Loader2
                          className="size-4 shrink-0 animate-spin text-primary"
                          strokeWidth={2}
                        />
                      ) : (
                        <span className="size-4 shrink-0 rounded-full border border-border-strong" />
                      )}
                      <span
                        className={
                          isDone
                            ? "text-muted-foreground"
                            : isActive
                              ? "font-medium text-foreground"
                              : "text-subtle-foreground"
                        }
                      >
                        {step.label}
                      </span>
                    </div>
                  );
                })}
              </div>

              <div className="space-y-2 pt-1">
                <Skeleton className="h-3.5 w-3/4" />
                <Skeleton className="h-3.5 w-full" />
                <Skeleton className="h-3.5 w-5/6" />
              </div>
            </div>
          </div>
        ) : !result ? (
          <EmptyState
            title="Bring your own binary"
            description="Drop any .exe, .dll, .so, or .o file on the left to inspect its stripped Ghidra pseudo-C, disassembly, and optional LLM reconstruction."
          />
        ) : (
          <Tabs defaultValue="pseudo" className="flex min-h-0 flex-1 flex-col">
            <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
              <TabsList>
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
