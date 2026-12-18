export interface BreakdownRow {
  name: string;
  verified: number;
  failed: number;
}

export interface MatrixCell {
  lang: string;
  bucket: string;
  verified: number;
  failed: number;
}

export interface RecentRun {
  job_key: string;
  domain: string;
  source_lang: string;
  arch: string;
  opt_level: string;
  status: "verified" | "failed" | string;
  error_stage: string | null;
  updated_at: string;
}

export interface ActiveRun {
  job_key: string;
  domain: string;
  source_lang: string;
  arch: string;
  opt_level: string;
  current_stage: string | null;
  updated_at: string;
}

export interface OverviewData {
  db_exists: boolean;
  output_dir: string;
  free_disk_gb: number | null;
  running: number;
  verified: number;
  failed: number;
  total: number;
  cached_sources: number;
  fuzz_pass_rate: number | null;
  throughput_per_min: number | null;
  last_updated: string | null;
  stages: Record<string, number>;
  by_lang: BreakdownRow[];
  by_arch: BreakdownRow[];
  by_opt: BreakdownRow[];
  matrix_lang_opt: MatrixCell[];
  matrix_lang_arch: MatrixCell[];
  active: ActiveRun[];
  recent: RecentRun[];
}

export interface SampleSummary {
  job_key: string;
  domain: string;
  source_lang: string;
  arch: string;
  opt_level: string;
  updated_at: string;
  compiler: string | null;
  difficulty: string | null;
  disasm_instructions: number | null;
  branch_count: number | null;
  fuzz_tests_passed: number | null;
  asan_ubsan_clean: boolean | null;
  num_functions: number | null;
}

export interface SiblingVariant {
  job_key: string;
  arch: string;
  opt_level: string;
  compiler: string | null;
  difficulty: string | null;
}

export interface SampleDetail extends SampleSummary {
  id: string;
  source_group_id: string;
  abi_kind?: string;
  ghidra_pseudo_c: string;
  disassembly: string;
  reasoning_trace: string;
  reconstructed_code: string;
  original_code: string;
  siblings?: SiblingVariant[];
}

export interface FailureItem {
  job_key: string;
  domain: string;
  source_lang: string;
  arch: string;
  opt_level: string;
  error_stage: string | null;
  error_message: string | null;
  updated_at: string;
}

export interface FailureGroup {
  stage: string;
  signature: string;
  count: number;
  sample_job_key: string;
  last_seen: string;
}

export interface GroupedFailuresResponse {
  db_exists: boolean;
  total_failures: number;
  groups: FailureGroup[];
}

export interface PaginatedResponse<T> {
  db_exists: boolean;
  total: number;
  limit: number;
  offset: number;
  items: T[];
  facets: {
    source_lang: string[];
    arch: string[];
    opt_level: string[];
    domain: string[];
    error_stage?: string[];
  };
}

export interface ListQuery {
  lang?: string;
  arch?: string;
  opt_level?: string;
  domain?: string;
  stage?: string;
  q?: string;
  limit?: number;
  offset?: number;
  include_facets?: boolean;
}

function buildParams(query: ListQuery): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }
  const s = params.toString();
  return s ? `?${s}` : "";
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, { signal });
  if (!res.ok) {
    throw new Error(`Request failed (${res.status}): ${res.statusText}`);
  }
  return (await res.json()) as T;
}

export interface ProviderInfo {
  id: string;
  label: string;
  description: string;
  default_model: string;
  models?: string[];
}

export interface ProviderModelsResponse {
  backend: string;
  models: string[];
  source: string;
  error: string | null;
}

export interface BatchConfig {
  llm_backend: string;
  generator_model: string;
  reconstructor_model: string;
  generator_reasoning_effort: string;
  reconstructor_reasoning_effort: string;
  llm_base_url: string;
  num_samples: number;
  start_index: number;
  langs: string[];
  archs: string[];
  opt_levels: string[];
  domains: string[];
  abi_kind: string;
  decompiler_backend: string;
  llm_workers: number;
  cpu_workers: number;
  min_free_disk_gb: number;
  export_every: number;
  output_dir: string;
  retry_failed: boolean;
  enable_obfuscation: boolean;
}

export interface RenderedBatchConfig {
  toml: string;
  powershell: string;
  cli: string;
  docker: string;
}

export interface ActiveBatchRun {
  pid: number;
  running: boolean;
  exit_code: number | null;
  started_at: string;
  command: string;
  config: BatchConfig;
  log_tail: string[];
}

export interface RunnerStatus {
  enabled: boolean;
  flag_enabled: boolean;
  pipeline_available: boolean;
  active_run: ActiveBatchRun | null;
  providers: ProviderInfo[];
  options: {
    langs: string[];
    archs: string[];
    opt_levels: string[];
    domains: string[];
    efforts: string[];
    decompilers: string[];
    abi_kinds: string[];
  };
}

export interface PlaygroundStatus {
  enabled: boolean;
  flag_enabled: boolean;
  pipeline_available: boolean;
  ghidra_available: boolean;
  supported_formats: string[];
  default_backend: string;
  default_model: string;
  default_effort: string;
  providers: ProviderInfo[];
  efforts: string[];
}

export interface PlaygroundStreamRequest {
  file: File;
  entry_offset: number;
  source_lang: string;
  arch: string;
  opt_level: string;
  run_llm: boolean;
  llm_backend?: string;
  reconstructor_model?: string;
  reconstructor_reasoning_effort?: string;
  llm_base_url?: string;
}

export interface PlaygroundAnalyzeRequest {
  filename: string;
  content_b64: string;
  entry_offset: number;
  source_lang: string;
  arch: string;
  opt_level: string;
  run_llm: boolean;
  llm_backend?: string;
  reconstructor_model?: string;
  reconstructor_reasoning_effort?: string;
  llm_base_url?: string;
}

export interface PlaygroundResult {
  filename: string;
  format: string;
  size_bytes: number;
  entry_address?: string;
  decompiled_c: string;
  disassembly: string;
  elapsed_seconds: number;
  reasoning_trace: string | null;
  reconstructed_code: string | null;
  llm_backend?: string | null;
  reconstructor_model?: string | null;
}

export interface SecretStatus {
  configured: boolean;
  masked: string | null;
}

export interface SettingsData {
  secrets: Record<string, SecretStatus>;
  defaults: {
    llm_base_url: string;
    opencode_zen_base_url: string;
    min_free_disk_gb: number;
    ghidra_timeout_seconds: number;
    max_repair_attempts: number;
  };
  auth_files: {
    codex_auth: boolean;
    opencode_auth: boolean;
  };
  tools: Record<string, boolean>;
  runtime: {
    output_dir: string;
    env_file_path?: string;
    env_file_exists: boolean;
    runner_enabled: boolean;
    playground_enabled: boolean;
    pipeline_available: boolean;
  };
  persisted_to_env?: boolean;
}

export interface ExportSummary {
  total_input_records: number;
  deduplicated_records: number;
  duplicates_removed: number;
  train_count: number;
  test_count: number;
  train_parquet: string;
  test_parquet: string;
  jsonl_path: string;
  updated_cards?: string[];
}

export interface SettingsUpdatePayload {
  openrouter_api_key?: string;
  opencode_api_key?: string;
  llm_api_key?: string;
  hf_token?: string;
  llm_base_url?: string;
  opencode_zen_base_url?: string;
  min_free_disk_gb?: number;
  ghidra_timeout_seconds?: number;
  max_repair_attempts?: number;
}

export interface PlaygroundTokens {
  input?: number | null;
  output?: number | null;
  reasoning?: number | null;
  total?: number | null;
}

export type PlaygroundStreamEvent =
  | { type: "stage"; stage: "ghidra" | "llm"; message: string }
  | { type: "ghidra_log"; line: string }
  | { type: "ghidra_done"; result: PlaygroundResult }
  | { type: "llm_event"; event: string; detail?: string }
  | { type: "llm_thinking"; delta: string }
  | { type: "llm_text"; delta: string }
  | { type: "llm_tokens"; tokens?: PlaygroundTokens | null; cost?: number | null; reason?: string | null }
  | { type: "done"; result: PlaygroundResult }
  | { type: "error"; detail: string };

async function postJson<T>(url: string, payload?: unknown): Promise<T> {
  const res = await fetch(url, {
    method: "POST",
    headers: payload !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: payload !== undefined ? JSON.stringify(payload) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  overview: (signal?: AbortSignal) => fetchJson<OverviewData>("/api/overview", signal),
  samples: (query: ListQuery, signal?: AbortSignal) =>
    fetchJson<PaginatedResponse<SampleSummary>>(`/api/samples${buildParams(query)}`, signal),
  sampleDetail: (jobKey: string, signal?: AbortSignal) =>
    fetchJson<SampleDetail>(`/api/samples/${encodeURIComponent(jobKey)}`, signal),
  failures: (query: ListQuery, signal?: AbortSignal) =>
    fetchJson<PaginatedResponse<FailureItem>>(`/api/failures${buildParams(query)}`, signal),
  groupedFailures: (query: ListQuery, signal?: AbortSignal) =>
    fetchJson<GroupedFailuresResponse>(`/api/failures/grouped${buildParams(query)}`, signal),
  providerModels: (
    backend: string,
    opts?: { baseUrl?: string; refresh?: boolean },
    signal?: AbortSignal
  ) => {
    const params = new URLSearchParams();
    if (opts?.baseUrl) params.set("base_url", opts.baseUrl);
    if (opts?.refresh) params.set("refresh", "true");
    const qs = params.toString();
    return fetchJson<ProviderModelsResponse>(
      `/api/providers/${encodeURIComponent(backend)}/models${qs ? `?${qs}` : ""}`,
      signal
    );
  },
  runnerStatus: (signal?: AbortSignal) => fetchJson<RunnerStatus>("/api/runner/status", signal),
  runnerRender: (payload: BatchConfig) =>
    postJson<RenderedBatchConfig>("/api/runner/render", payload),
  runnerStart: (payload: BatchConfig) => postJson<ActiveBatchRun>("/api/runner/start", payload),
  runnerStop: () => postJson<{ stopped: boolean; detail?: string }>("/api/runner/stop"),
  playgroundStatus: (signal?: AbortSignal) =>
    fetchJson<PlaygroundStatus>("/api/playground/status", signal),
  playgroundAnalyze: (payload: PlaygroundAnalyzeRequest) =>
    postJson<PlaygroundResult>("/api/playground/analyze", payload),
  playgroundAnalyzeStream: async (
    payload: PlaygroundStreamRequest,
    onEvent: (event: PlaygroundStreamEvent) => void,
    signal?: AbortSignal
  ): Promise<void> => {
    const form = new FormData();
    form.append("file", payload.file, payload.file.name);
    form.append("entry_offset", String(payload.entry_offset));
    form.append("source_lang", payload.source_lang);
    form.append("arch", payload.arch);
    form.append("opt_level", payload.opt_level);
    form.append("run_llm", String(payload.run_llm));
    if (payload.llm_backend) form.append("llm_backend", payload.llm_backend);
    if (payload.reconstructor_model) form.append("reconstructor_model", payload.reconstructor_model);
    if (payload.reconstructor_reasoning_effort) {
      form.append("reconstructor_reasoning_effort", payload.reconstructor_reasoning_effort);
    }
    if (payload.llm_base_url) form.append("llm_base_url", payload.llm_base_url);

    const res = await fetch("/api/playground/analyze/stream", {
      method: "POST",
      body: form,
      signal,
    });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const body = (await res.json()) as { detail?: string };
        if (body.detail) detail = body.detail;
      } catch {
        // ignore
      }
      throw new Error(detail);
    }
    const reader = res.body?.getReader();
    if (!reader) throw new Error("Streaming response body is unavailable.");
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const raw of lines) {
        const line = raw.trim();
        if (!line) continue;
        try {
          onEvent(JSON.parse(line) as PlaygroundStreamEvent);
        } catch {
          // ignore malformed line
        }
      }
    }
    if (buffer.trim()) {
      try {
        onEvent(JSON.parse(buffer.trim()) as PlaygroundStreamEvent);
      } catch {
        // ignore trailing partial line
      }
    }
  },
  settings: (signal?: AbortSignal) => fetchJson<SettingsData>("/api/settings", signal),
  saveSettings: (payload: SettingsUpdatePayload) =>
    postJson<SettingsData>("/api/settings", payload),
  exportParquet: () => postJson<ExportSummary>("/api/export"),
};
