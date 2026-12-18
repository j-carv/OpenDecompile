import type { SelectOption } from "@/components/ui/dropdown";
import type { ProviderInfo } from "@/lib/api";

export const FALLBACK_PROVIDERS: ProviderInfo[] = [
  {
    id: "opencode_cli",
    label: "OpenCode CLI",
    description: "Headless opencode run (free-tier opencode/* and OpenCode Go models).",
    default_model: "opencode/deepseek-v4.1-flash-free",
    models: [
      "opencode/deepseek-v4.1-flash-free",
      "opencode/big-pickle",
      "opencode/nemotron-3.5-lightning-free",
      "opencode/nemotron-3.5-super-vl-free",
      "opencode/mimo-v2.6-flash-free",
      "opencode/flint-v1.1-free",
      "opencode/hy4-flash-free",
      "opencode/iceman-free",
      "opencode/muse-ember-1.1-free",
      "opencode/subq-savant-1.4-free",
      "opencode-go/qwen4-max",
      "opencode-go/deepseek-v4-pro",
      "opencode-go/gpt-6-luna",
      "opencode-go/claude-haiku-5-5",
      "opencode-go/gemini-4-argon",
    ],
  },
  {
    id: "opencode_zen",
    label: "OpenCode Zen API",
    description: "OpenAI-compatible endpoint at opencode.ai/zen/v1 (OPENCODE_API_KEY).",
    default_model: "qwen3-coder",
    models: ["qwen3-coder", "gpt-5-nano", "claude-sonnet-4", "deepseek-r1"],
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    description: "Unified API across frontier & open-weight models (OPENROUTER_API_KEY).",
    default_model: "qwen/qwen3-coder",
    models: [
      "qwen/qwen3-coder",
      "deepseek/deepseek-r1",
      "deepseek/deepseek-chat-v3-0324",
      "openai/gpt-4.1-mini",
      "anthropic/claude-sonnet-4",
      "google/gemini-2.5-flash",
      "google/gemini-2.5-pro",
    ],
  },
  {
    id: "codex_cli",
    label: "Codex CLI",
    description: "Headless codex exec using an authenticated ChatGPT/Codex session.",
    default_model: "gpt-6-luna",
    models: ["gpt-6-luna", "gpt-6.1-sol", "gpt-6.3-astra", "o4-mini"],
  },
  {
    id: "openai_api",
    label: "OpenAI-Compatible / Ollama",
    description: "Any OpenAI-compatible HTTP endpoint (including local Ollama).",
    default_model: "qwen2.5-coder:14b",
    models: [
      "qwen2.5-coder:14b",
      "qwen2.5-coder:32b",
      "qwen2.5-coder:7b",
      "deepseek-r1:14b",
      "gpt-4.1-mini",
      "gpt-4.1",
    ],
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
