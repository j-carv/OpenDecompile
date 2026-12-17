import { useEffect, useState, type ChangeEvent } from "react";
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

  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PlaygroundResult | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api
      .playgroundStatus(controller.signal)
      .then(setStatus)
      .catch(() => setStatus(null));
    return () => controller.abort();
  }, []);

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
      });
      setResult(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Analysis failed");
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col gap-1.5 lg:flex-row">
      {/* Left island: Upload & static analysis controls */}
      <section className="island flex w-full shrink-0 flex-col overflow-hidden lg:w-[340px]">
        <header className="flex h-10 shrink-0 items-center justify-between border-b border-border px-3.5">
          <h1 className="text-xs font-semibold text-foreground">Playground</h1>
          <Badge variant={status?.enabled ? "success" : "neutral"}>
            {status?.enabled ? "enabled" : "read-only"}
          </Badge>
        </header>

        <div className="code-scroll flex-1 space-y-4 overflow-y-auto p-4 text-xs">
          <p className="leading-relaxed text-muted-foreground">
            Upload a compiled binary (<code className="font-mono text-foreground">.exe</code>,{" "}
            <code className="font-mono text-foreground">.dll</code>,{" "}
            <code className="font-mono text-foreground">.so</code>,{" "}
            <code className="font-mono text-foreground">.o</code>, ELF) for{" "}
            <span className="text-foreground">static</span> headless decompilation. Uploaded files
            are never executed.
          </p>

          {status && !status.enabled && (
            <div className="rounded-md border border-border bg-surface p-3 text-[11px] leading-relaxed text-muted-foreground">
              Playground is off by default to keep the UI strictly read-only. Enable it with{" "}
              <code className="font-mono text-foreground">--enable-playground</code> or{" "}
              <code className="font-mono text-foreground">OPENDECOMPILE_ENABLE_PLAYGROUND=1</code>.
            </div>
          )}

          <label className="flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-lg border border-dashed border-border-strong bg-surface/50 px-3 py-5 text-center transition-colors hover:border-primary/60 hover:bg-surface">
            <Upload className="size-4 text-muted-foreground" strokeWidth={1.75} />
            <span className="font-mono text-xs text-foreground">
              {file ? file.name : "Choose binary (.exe, .dll, .so, .o)"}
            </span>
            {file && (
              <span className="font-mono text-[10px] text-subtle-foreground">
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

          <div className="space-y-2.5">
            <div>
              <label className="mb-1 block text-[11px] text-muted-foreground">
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
                <label className="mb-1 block text-[11px] text-muted-foreground">Lang</label>
                <NativeSelect value={lang} onChange={(e) => setLang(e.target.value)}>
                  <option value="c">c</option>
                  <option value="cpp">cpp</option>
                  <option value="rust">rust</option>
                  <option value="zig">zig</option>
                </NativeSelect>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-muted-foreground">Arch</label>
                <NativeSelect value={arch} onChange={(e) => setArch(e.target.value)}>
                  <option value="x86_64">x86_64</option>
                  <option value="aarch64">aarch64</option>
                </NativeSelect>
              </div>
              <div>
                <label className="mb-1 block text-[11px] text-muted-foreground">Opt</label>
                <NativeSelect value={optLevel} onChange={(e) => setOptLevel(e.target.value)}>
                  <option value="-O0">-O0</option>
                  <option value="-O1">-O1</option>
                  <option value="-Os">-Os</option>
                  <option value="-O2">-O2</option>
                  <option value="-O3">-O3</option>
                </NativeSelect>
              </div>
            </div>

            <label className="flex items-center gap-2 pt-1 text-xs text-secondary-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={runLlm}
                onChange={(e) => setRunLlm(e.target.checked)}
                className="accent-primary"
              />
              Reconstruct &amp; explain with configured LLM
            </label>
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
            <Cpu className="size-3.5" strokeWidth={1.75} />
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
            <header className="flex h-10 shrink-0 items-center justify-between gap-3 border-b border-border px-3">
              <TabsList>
                <TabsTrigger value="pseudo">Ghidra pseudo-C</TabsTrigger>
                <TabsTrigger value="disasm">Disassembly</TabsTrigger>
                {result.reconstructed_code && (
                  <TabsTrigger value="reconstructed">Reconstructed</TabsTrigger>
                )}
                {result.reasoning_trace && <TabsTrigger value="reasoning">Reasoning</TabsTrigger>}
              </TabsList>
              <span className="truncate font-mono text-[11px] text-subtle-foreground">
                {result.filename} · {result.format} · {result.elapsed_seconds}s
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
                  label="LLM reconstructed source"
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
                <div className="max-w-[72ch] whitespace-pre-wrap text-[13.5px] leading-[1.7] text-foreground">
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
