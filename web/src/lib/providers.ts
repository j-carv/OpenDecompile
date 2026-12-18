import { useCallback, useEffect, useState } from "react";
import type { SelectOption } from "@/components/ui/dropdown";
import { api, type ProviderInfo } from "@/lib/api";

export const FALLBACK_PROVIDERS: ProviderInfo[] = [
  {
    id: "opencode_cli",
    label: "OpenCode CLI",
    description: "Headless opencode run (free-tier opencode/* and OpenCode Go models).",
    default_model: "opencode/deepseek-v4.1-flash-free",
  },
  {
    id: "opencode_zen",
    label: "OpenCode Zen API",
    description: "OpenAI-compatible endpoint at opencode.ai/zen/v1 (OPENCODE_API_KEY).",
    default_model: "deepseek-v4.1-flash-free",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    description: "Unified API across frontier & open-weight models (OPENROUTER_API_KEY).",
    default_model: "qwen/qwen3-coder",
  },
  {
    id: "codex_cli",
    label: "Codex CLI",
    description: "Headless codex exec using an authenticated ChatGPT/Codex session.",
    default_model: "gpt-6-luna",
  },
  {
    id: "openai_api",
    label: "OpenAI-Compatible / Ollama",
    description: "Any OpenAI-compatible HTTP endpoint (including local Ollama).",
    default_model: "",
  },
];

const PROVIDER_BADGES: Record<string, string> = {
  opencode_cli: "free",
  opencode_zen: "api",
  openrouter: "api",
  codex_cli: "cli",
  openai_api: "local / api",
};

export function toProviderOptions(providers: ProviderInfo[]): SelectOption[] {
  const list = providers.length > 0 ? providers : FALLBACK_PROVIDERS;
  return list.map((p) => ({
    value: p.id,
    label: p.label,
    description: p.description,
    badge: PROVIDER_BADGES[p.id],
  }));
}

const EFFORT_META: Record<string, { label: string; description: string }> = {
  none: { label: "none", description: "Fastest · no extra thinking tokens" },
  low: { label: "low", description: "Light reasoning · good for generation" },
  medium: { label: "medium", description: "Balanced · best for reconstruction" },
  high: { label: "high", description: "Deep reasoning · slower & pricier" },
  xhigh: { label: "xhigh", description: "Maximum depth on supported models" },
  max: { label: "max", description: "Unbounded reasoning budget" },
};

export function toEffortOptions(efforts: string[]): SelectOption[] {
  const list = efforts.length > 0 ? efforts : ["none", "low", "medium", "high", "xhigh", "max"];
  return list.map((ef) => ({
    value: ef,
    label: EFFORT_META[ef]?.label ?? ef,
    description: EFFORT_META[ef]?.description,
    mono: true,
  }));
}

export function useProviderModels(backend: string, baseUrl: string, enabled = true) {
  const [models, setModels] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [forceRefresh, setForceRefresh] = useState(false);

  const refresh = useCallback(() => {
    setForceRefresh(true);
    setReloadTick((t) => t + 1);
  }, []);

  useEffect(() => {
    if (!enabled || !backend) return;
    const controller = new AbortController();
    const timer = window.setTimeout(
      () => {
        setLoading(true);
        api
          .providerModels(
            backend,
            {
              baseUrl: backend === "openai_api" ? baseUrl : undefined,
              refresh: forceRefresh,
            },
            controller.signal
          )
          .then((res) => {
            setModels(res.models);
            setError(res.error);
          })
          .catch((err: unknown) => {
            if (err instanceof DOMException && err.name === "AbortError") return;
            setModels([]);
            setError(err instanceof Error ? err.message : "Failed to fetch models");
          })
          .finally(() => {
            setLoading(false);
            setForceRefresh(false);
          });
      },
      backend === "openai_api" ? 250 : 0
    );

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [backend, baseUrl, enabled, reloadTick, forceRefresh]);

  return { models, loading, error, refresh };
}
