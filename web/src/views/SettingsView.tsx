import { useEffect, useState } from "react";
import {
  Check,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Save,
  Server,
  Settings,
  Sliders,
  XCircle,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, type SettingsData, type SettingsUpdatePayload } from "@/lib/api";

interface UiPrefs {
  defaultSidebarExpanded: boolean;
  autoConnectLive: boolean;
}

const PREFS_KEY = "opendecompile_ui_prefs_v1";

export function loadUiPrefs(): UiPrefs {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<UiPrefs>;
      return {
        defaultSidebarExpanded: parsed.defaultSidebarExpanded ?? true,
        autoConnectLive: parsed.autoConnectLive ?? true,
      };
    }
  } catch {
    // ignore storage errors
  }
  return { defaultSidebarExpanded: true, autoConnectLive: true };
}

function saveUiPrefs(prefs: UiPrefs) {
  try {
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage errors
  }
}

interface SecretRowProps {
  label: string;
  envName: string;
  placeholder: string;
  status?: { configured: boolean; masked: string | null };
  value: string;
  cleared: boolean;
  onChange: (v: string) => void;
  onClear: () => void;
}

function SecretField({
  label,
  envName,
  placeholder,
  status,
  value,
  cleared,
  onChange,
  onClear,
}: SecretRowProps) {
  const [visible, setVisible] = useState(false);

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label className="text-xs font-medium text-foreground">
          {label} <span className="font-mono text-[11px] text-subtle-foreground">({envName})</span>
        </label>
        {cleared ? (
          <Badge variant="warning">will clear</Badge>
        ) : status?.configured ? (
          <div className="flex items-center gap-2">
            <Badge variant="success" className="font-mono">
              {status.masked ?? "configured"}
            </Badge>
            <button
              type="button"
              onClick={onClear}
              className="text-[11px] text-subtle-foreground hover:text-destructive cursor-pointer"
            >
              Clear
            </button>
          </div>
        ) : (
          <Badge variant="neutral">not set</Badge>
        )}
      </div>
      <div className="relative">
        <Input
          type={visible ? "text" : "password"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={status?.configured && !cleared ? "Leave blank to keep existing" : placeholder}
          className="pr-10 font-mono text-[13px]"
          autoComplete="off"
        />
        <button
          type="button"
          onClick={() => setVisible((v) => !v)}
          aria-label={visible ? `Hide ${label}` : `Show ${label}`}
          className="absolute right-2.5 top-2.5 text-subtle-foreground hover:text-foreground cursor-pointer"
        >
          {visible ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
        </button>
      </div>
    </div>
  );
}

export function SettingsView({
  onPrefsChanged,
}: {
  onPrefsChanged?: (prefs: UiPrefs) => void;
}) {
  const [data, setData] = useState<SettingsData | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savedBanner, setSavedBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [openrouterKey, setOpenrouterKey] = useState("");
  const [opencodeKey, setOpencodeKey] = useState("");
  const [llmApiKey, setLlmApiKey] = useState("");
  const [hfToken, setHfToken] = useState("");
  const [clearedKeys, setClearedKeys] = useState<Record<string, boolean>>({});

  const [llmBaseUrl, setLlmBaseUrl] = useState("");
  const [zenBaseUrl, setZenBaseUrl] = useState("");
  const [minDiskGb, setMinDiskGb] = useState("5");
  const [ghidraTimeout, setGhidraTimeout] = useState("180");
  const [maxRepair, setMaxRepair] = useState("0");

  const [uiPrefs, setUiPrefs] = useState<UiPrefs>(() => loadUiPrefs());

  useEffect(() => {
    const controller = new AbortController();
    api
      .settings(controller.signal)
      .then((res) => {
        setData(res);
        setLlmBaseUrl(res.defaults.llm_base_url);
        setZenBaseUrl(res.defaults.opencode_zen_base_url);
        setMinDiskGb(String(res.defaults.min_free_disk_gb));
        setGhidraTimeout(String(res.defaults.ghidra_timeout_seconds));
        setMaxRepair(String(res.defaults.max_repair_attempts));
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load settings");
      })
      .finally(() => setLoading(false));
    return () => controller.abort();
  }, []);

  function updatePref<K extends keyof UiPrefs>(key: K, val: UiPrefs[K]) {
    const next = { ...uiPrefs, [key]: val };
    setUiPrefs(next);
    saveUiPrefs(next);
    onPrefsChanged?.(next);
  }

  async function handleSave() {
    setSaving(true);
    setSavedBanner(null);
    setError(null);
    try {
      const payload: SettingsUpdatePayload = {
        llm_base_url: llmBaseUrl.trim(),
        opencode_zen_base_url: zenBaseUrl.trim(),
        min_free_disk_gb: Math.max(1, Number.parseFloat(minDiskGb || "5")),
        ghidra_timeout_seconds: Math.max(10, Number.parseInt(ghidraTimeout || "180", 10)),
        max_repair_attempts: Math.min(3, Math.max(0, Number.parseInt(maxRepair || "0", 10))),
      };
      if (clearedKeys.OPENROUTER_API_KEY) payload.openrouter_api_key = "";
      else if (openrouterKey.trim()) payload.openrouter_api_key = openrouterKey.trim();

      if (clearedKeys.OPENCODE_API_KEY) payload.opencode_api_key = "";
      else if (opencodeKey.trim()) payload.opencode_api_key = opencodeKey.trim();

      if (clearedKeys.GHIDRA_RE_LLM_API_KEY) payload.llm_api_key = "";
      else if (llmApiKey.trim()) payload.llm_api_key = llmApiKey.trim();

      if (clearedKeys.HF_TOKEN) payload.hf_token = "";
      else if (hfToken.trim()) payload.hf_token = hfToken.trim();

      const updated = await api.saveSettings(payload);
      setData(updated);
      setOpenrouterKey("");
      setOpencodeKey("");
      setLlmApiKey("");
      setHfToken("");
      setClearedKeys({});
      setSavedBanner(
        updated.persisted_to_env
          ? "Saved to runtime environment and .env."
          : "Applied to running container environment."
      );
      window.setTimeout(() => setSavedBanner(null), 4000);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="island flex h-full min-h-0 flex-1 flex-col overflow-hidden">
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-border px-5">
        <div className="flex items-center gap-2.5">
          <span className="flex size-7 items-center justify-center rounded-lg border border-primary/25 bg-primary-soft text-primary">
            <Settings className="size-3.5" strokeWidth={2} />
          </span>
          <div>
            <h1 className="text-sm font-semibold leading-tight text-foreground">Settings</h1>
            <p className="text-[11px] text-subtle-foreground">
              API credentials, pipeline defaults &amp; container diagnostics
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2.5">
          {savedBanner && (
            <span className="inline-flex items-center gap-1.5 text-xs text-success">
              <Check className="size-3.5" />
              {savedBanner}
            </span>
          )}
          <Button onClick={() => void handleSave()} disabled={saving || loading}>
            <Save className="size-3.5" strokeWidth={1.75} />
            {saving ? "Saving..." : "Save changes"}
          </Button>
        </div>
      </header>

      <div className="code-scroll min-h-0 flex-1 overflow-y-auto p-5">
        {loading && !data ? (
          <div className="mx-auto max-w-4xl space-y-4">
            <Skeleton className="h-48 w-full" />
            <Skeleton className="h-48 w-full" />
          </div>
        ) : (
          <div className="mx-auto grid max-w-5xl grid-cols-1 gap-5 lg:grid-cols-2">
            {error && (
              <div className="lg:col-span-2 rounded-lg border border-destructive/30 bg-destructive-soft px-4 py-2.5 text-xs text-destructive">
                {error}
              </div>
            )}

            {/* API Keys */}
            <section className="space-y-4 rounded-xl border border-border bg-canvas/45 p-5">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                <KeyRound className="size-3.5 text-primary/85" strokeWidth={2} />
                API Keys &amp; Tokens
              </div>
              <p className="text-xs leading-relaxed text-subtle-foreground">
                Keys are stored only in the runtime environment / <code className="font-mono">.env</code>{" "}
                and never echoed back in plain text.
              </p>

              <SecretField
                label="OpenRouter Key"
                envName="OPENROUTER_API_KEY"
                placeholder="sk-or-v1-..."
                status={data?.secrets.OPENROUTER_API_KEY}
                value={openrouterKey}
                cleared={Boolean(clearedKeys.OPENROUTER_API_KEY)}
                onChange={(v) => {
                  setOpenrouterKey(v);
                  setClearedKeys((c) => ({ ...c, OPENROUTER_API_KEY: false }));
                }}
                onClear={() => {
                  setOpenrouterKey("");
                  setClearedKeys((c) => ({ ...c, OPENROUTER_API_KEY: true }));
                }}
              />

              <SecretField
                label="OpenCode Zen Key"
                envName="OPENCODE_API_KEY"
                placeholder="opencode-..."
                status={data?.secrets.OPENCODE_API_KEY}
                value={opencodeKey}
                cleared={Boolean(clearedKeys.OPENCODE_API_KEY)}
                onChange={(v) => {
                  setOpencodeKey(v);
                  setClearedKeys((c) => ({ ...c, OPENCODE_API_KEY: false }));
                }}
                onClear={() => {
                  setOpencodeKey("");
                  setClearedKeys((c) => ({ ...c, OPENCODE_API_KEY: true }));
                }}
              />

              <SecretField
                label="OpenAI-Compatible Key"
                envName="GHIDRA_RE_LLM_API_KEY"
                placeholder="sk-... (optional for Ollama)"
                status={data?.secrets.GHIDRA_RE_LLM_API_KEY}
                value={llmApiKey}
                cleared={Boolean(clearedKeys.GHIDRA_RE_LLM_API_KEY)}
                onChange={(v) => {
                  setLlmApiKey(v);
                  setClearedKeys((c) => ({ ...c, GHIDRA_RE_LLM_API_KEY: false }));
                }}
                onClear={() => {
                  setLlmApiKey("");
                  setClearedKeys((c) => ({ ...c, GHIDRA_RE_LLM_API_KEY: true }));
                }}
              />

              <SecretField
                label="Hugging Face Token"
                envName="HF_TOKEN"
                placeholder="hf_..."
                status={data?.secrets.HF_TOKEN}
                value={hfToken}
                cleared={Boolean(clearedKeys.HF_TOKEN)}
                onChange={(v) => {
                  setHfToken(v);
                  setClearedKeys((c) => ({ ...c, HF_TOKEN: false }));
                }}
                onClear={() => {
                  setHfToken("");
                  setClearedKeys((c) => ({ ...c, HF_TOKEN: true }));
                }}
              />
            </section>

            {/* Runtime & Endpoint Defaults */}
            <div className="space-y-5">
              <section className="space-y-4 rounded-xl border border-border bg-canvas/45 p-5">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  <Sliders className="size-3.5 text-primary/85" strokeWidth={2} />
                  Runtime &amp; Endpoint Defaults
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                    Default OpenAI-Compatible Base URL
                  </label>
                  <Input
                    value={llmBaseUrl}
                    onChange={(e) => setLlmBaseUrl(e.target.value)}
                    placeholder="http://host.docker.internal:11434/v1"
                    className="font-mono text-[13px]"
                  />
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                    OpenCode Zen Base URL
                  </label>
                  <Input
                    value={zenBaseUrl}
                    onChange={(e) => setZenBaseUrl(e.target.value)}
                    placeholder="https://opencode.ai/zen/v1"
                    className="font-mono text-[13px]"
                  />
                </div>

                <div className="grid grid-cols-3 gap-3">
                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                      Min disk (GB)
                    </label>
                    <Input
                      type="number"
                      min={1}
                      step={0.5}
                      value={minDiskGb}
                      onChange={(e) => setMinDiskGb(e.target.value)}
                      className="font-mono"
                    />
                  </div>
                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                      Ghidra timeout (s)
                    </label>
                    <Input
                      type="number"
                      min={10}
                      max={1800}
                      value={ghidraTimeout}
                      onChange={(e) => setGhidraTimeout(e.target.value)}
                      className="font-mono"
                    />
                  </div>
                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
                      Max repairs
                    </label>
                    <Input
                      type="number"
                      min={0}
                      max={3}
                      value={maxRepair}
                      onChange={(e) => setMaxRepair(e.target.value)}
                      className="font-mono"
                    />
                  </div>
                </div>
              </section>

              {/* UI Preferences */}
              <section className="space-y-3 rounded-xl border border-border bg-canvas/45 p-5">
                <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  Interface Preferences
                </div>
                <div className="divide-y divide-border rounded-lg border border-border bg-surface/50">
                  <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
                    <div>
                      <div className="text-sm font-medium text-foreground">
                        Start with sidebar expanded
                      </div>
                      <div className="text-xs text-subtle-foreground">
                        Remember sidebar layout across reloads
                      </div>
                    </div>
                    <Switch
                      checked={uiPrefs.defaultSidebarExpanded}
                      onCheckedChange={(v) => updatePref("defaultSidebarExpanded", v)}
                      ariaLabel="Start with sidebar expanded"
                    />
                  </div>
                  <div className="flex items-center justify-between gap-4 px-3.5 py-2.5">
                    <div>
                      <div className="text-sm font-medium text-foreground">
                        Auto-connect live SSE stream
                      </div>
                      <div className="text-xs text-subtle-foreground">
                        Stream live pipeline updates automatically on startup
                      </div>
                    </div>
                    <Switch
                      checked={uiPrefs.autoConnectLive}
                      onCheckedChange={(v) => updatePref("autoConnectLive", v)}
                      ariaLabel="Auto-connect live SSE stream"
                    />
                  </div>
                </div>
              </section>
            </div>

            {/* System Diagnostics */}
            {data && (
              <section className="lg:col-span-2 space-y-3 rounded-xl border border-border bg-canvas/45 p-5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                    <Server className="size-3.5 text-primary/85" strokeWidth={2} />
                    Container &amp; Toolchain Diagnostics
                  </div>
                  <span className="font-mono text-xs text-subtle-foreground">
                    output: {data.runtime.output_dir} · env:{" "}
                    {data.runtime.env_file_path ?? ".env"}
                  </span>
                </div>

                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                  {[
                    { label: "Codex auth.json", ok: data.auth_files.codex_auth },
                    { label: "OpenCode auth.json", ok: data.auth_files.opencode_auth },
                    { label: "Batch Runner", ok: data.runtime.runner_enabled },
                    { label: "Playground", ok: data.runtime.playground_enabled },
                    ...Object.entries(data.tools).map(([name, ok]) => ({
                      label: name,
                      ok,
                    })),
                  ].map((item) => (
                    <div
                      key={item.label}
                      className="flex items-center justify-between gap-2 rounded-lg border border-border bg-surface/50 px-3 py-2 text-xs"
                    >
                      <span className="truncate font-mono text-secondary-foreground">
                        {item.label}
                      </span>
                      {item.ok ? (
                        <CheckCircle2 className="size-3.5 shrink-0 text-success" />
                      ) : (
                        <XCircle className="size-3.5 shrink-0 text-subtle-foreground" />
                      )}
                    </div>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
