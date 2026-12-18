import { useEffect, useMemo, useState, type ChangeEvent } from "react";
import { Cpu, Upload } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { EmptyState } from "@/components/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api, type PlaygroundResult, type PlaygroundStatus } from "@/lib/api";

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
  const [offsetText, setOffsetText] = useState("0x0");
  const [lang, setLang] = useState("c");
  const [arch, setArch] = useState("x86_64");
  const [optLevel, setOptLevel] = useState("-O2");
  const [runLlm, setRunLlm] = useState(false);

  const [llmBackend, setLlmBackend] = useState("opencode_cli");
  const [llmModel, setLlmModel] = useState("opencode/qwen3-coder");
  const [llmEffort, setLlmEffort] = useState("medium");
  const [llmBaseUrl, setLlmBaseUrl] = useState("");

  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PlaygroundResult | null>(null);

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

  const providers = status?.providers ?? [];
  const currentProvider = useMemo(
    () => providers.find((p) => p.id === llmBackend) ?? null,
    [providers, llmBackend]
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
    <div className="flex h-full min-h-0 flex-1 flex-col gap-2 lg:flex-row">
      {/* Left island: Upload & static analysis controls */}
      <section className="island flex min-h-0 w-full shrink-0 flex-col overflow-hidden lg:w-[400px]">
        <header className="flex h-11 shrink-0 items-center justify-between border-b border-border px-4">
          <h1 className="text-sm font-semibold text-foreground">Playground</h1>
          <Badge variant={status?.enabled ? "success" : "neutral"}>
            {status?.enabled ? "enabled" : "read-only"}
          </Badge>
        </header>

        <div className="code-scroll flex-1 space-y-4 overflow-y-auto p-4 text-sm">
          <p className="text-xs leading-relaxed text-muted-foreground">
            Upload a compiled binary (<code className="font-mono text-foreground">.exe</code>,{" "}
            <code className="font-mono text-foreground">.dll</code>,{" "}
            <code className="font-mono text-foreground">.so</code>,{" "}
            <code className="font-mono text-foreground">.o</code>, ELF) for{" "}
            <span className="text-foreground">static</span> headless decompilation. Uploaded files
            are never executed.
          </p>

          {status && !status.enabled && (
            <div className="rounded-md border border-border bg-surface p-3 text-xs leading-relaxed text-muted-foreground">
              {!status.pipeline_available ? (
                <>
                  The lightweight UI image does not include Ghidra. Run{" "}
                  <code className="font-mono text-foreground">
                    python -m src.ui_server --enable-playground
                  </code>{" "}
                  inside <code className="font-mono text-foreground">ghidra-re-dataset</code> to
                  analyze binaries here.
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

          <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border-strong bg-surface/50 px-4 py-6 text-center transition-colors hover:border-primary/60 hover:bg-surface">
            <Upload className="size-5 text-muted-foreground" strokeWidth={1.75} />
            <span className="font-mono text-xs text-foreground">
              {file ? file.name : "Choose binary (.exe, .dll, .so, .o)"}
            </span>
            {file && (
              <span className="font-mono text-xs text-subtle-foreground">
                {(file.size / 1024).toFixed(1)} KB
              </span>
            )}
            <input
              type="file"
              accept=".exe,.dll,.so,.o,.elf,.bin"
              onChange={onFileChange}
              className="sr-only"
            />
          </label>

          <div className="space-y-3">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                Entry offset (hex or decimal)
              </label>
              <Input
                value={offsetText}
                onChange={(e) => setOffsetText(e.target.value)}
                placeholder="0x0"
                className="font-mono"
              />
            </div>

            <div className="grid grid-cols-3 gap-2">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Lang
                </label>
                <NativeSelect value={lang} onChange={(e) => setLang(e.target.value)} className="w-full">
                  <option value="c">c</option>
                  <option value="cpp">cpp</option>
                  <option value="rust">rust</option>
                  <option value="zig">zig</option>
                </NativeSelect>
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Arch
                </label>
                <NativeSelect value={arch} onChange={(e) => setArch(e.target.value)} className="w-full">
                  <option value="x86_64">x86_64</option>
                  <option value="aarch64">aarch64</option>
                </NativeSelect>
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Opt
                </label>
                <NativeSelect
                  value={optLevel}
                  onChange={(e) => setOptLevel(e.target.value)}
                  className="w-full"
                >
                  <option value="-O0">-O0</option>
                  <option value="-O1">-O1</option>
                  <option value="-Os">-Os</option>
                  <option value="-O2">-O2</option>
                  <option value="-O3">-O3</option>
                </NativeSelect>
              </div>
            </div>

            <label className="flex items-center gap-2 pt-1 text-sm text-secondary-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={runLlm}
                onChange={(e) => setRunLlm(e.target.checked)}
                className="accent-primary"
              />
              Reconstruct &amp; explain with LLM
            </label>

            {runLlm && (
              <div className="space-y-3 rounded-lg border border-border bg-surface/40 p-3">
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">
                    Provider / backend
                  </label>
                  <NativeSelect
                    value={llmBackend}
                    onChange={(e) => handleBackendChange(e.target.value)}
                    className="w-full"
                  >
                    {(providers.length > 0
                      ? providers
                      : [
                          { id: "opencode_cli", label: "OpenCode CLI" },
                          { id: "opencode_zen", label: "OpenCode Zen API" },
                          { id: "openrouter", label: "OpenRouter" },
                          { id: "codex_cli", label: "Codex CLI" },
                          { id: "openai_api", label: "OpenAI-Compatible / Ollama" },
                        ]
                    ).map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </NativeSelect>
                </div>

                <datalist id="playground-provider-models">
                  {(currentProvider?.models ?? []).map((m) => (
                    <option key={m} value={m} />
                  ))}
                </datalist>

                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">
                    Model (pick or type custom)
                  </label>
                  <Input
                    list="playground-provider-models"
                    value={llmModel}
                    onChange={(e) => setLlmModel(e.target.value)}
                    placeholder="e.g. opencode/qwen3-coder"
                    className="font-mono"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">
                    Reasoning effort
                  </label>
                  <NativeSelect
                    value={llmEffort}
                    onChange={(e) => setLlmEffort(e.target.value)}
                    className="w-full"
                  >
                    {(status?.efforts ?? ["none", "low", "medium", "high", "xhigh", "max"]).map(
                      (ef) => (
                        <option key={ef} value={ef}>
                          {ef}
                        </option>
                      )
                    )}
                  </NativeSelect>
                </div>

                {llmBackend === "openai_api" && (
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">
                      Base URL
                    </label>
                    <Input
                      value={llmBaseUrl}
                      onChange={(e) => setLlmBaseUrl(e.target.value)}
                      placeholder="http://host.docker.internal:11434/v1"
                      className="font-mono"
                    />
                  </div>
                )}
              </div>
            )}
          </div>

          {error && (
            <div className="rounded-md border border-destructive/30 bg-destructive-soft px-3 py-2 text-xs text-destructive">
              {error}
            </div>
          )}

          <Button
            onClick={() => void handleAnalyze()}
            disabled={!file || running || status?.enabled === false}
            className="w-full"
          >
            <Cpu className="size-4" strokeWidth={1.75} />
            {running ? "Analyzing..." : "Analyze binary"}
          </Button>
        </div>
      </section>

      {/* Right island: Results */}
      <section className="island flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        {!result ? (
          <EmptyState
            title="Bring your own binary"
            description="Drop any .exe, .dll, .so, or .o file on the left to inspect its stripped Ghidra pseudo-C, disassembly, and optional LLM reconstruction."
          />
        ) : (
          <Tabs defaultValue="pseudo" className="flex min-h-0 flex-1 flex-col">
            <header className="flex h-11 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
              <TabsList>
                <TabsTrigger value="pseudo">Ghidra pseudo-C</TabsTrigger>
                <TabsTrigger value="disasm">Disassembly</TabsTrigger>
                {result.reconstructed_code && (
                  <TabsTrigger value="reconstructed">Reconstructed</TabsTrigger>
                )}
                {result.reasoning_trace && <TabsTrigger value="reasoning">Reasoning</TabsTrigger>}
              </TabsList>
              <span className="truncate font-mono text-xs text-subtle-foreground">
                {result.filename} · {result.format} · {result.elapsed_seconds}s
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
