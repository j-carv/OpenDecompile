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

export interface PlaygroundStatus {
  enabled: boolean;
  ghidra_available: boolean;
  supported_formats: string[];
}

export interface PlaygroundAnalyzeRequest {
  filename: string;
  content_b64: string;
  entry_offset: number;
  source_lang: string;
  arch: string;
  opt_level: string;
  run_llm: boolean;
}

export interface PlaygroundResult {
  filename: string;
  format: string;
  size_bytes: number;
  decompiled_c: string;
  disassembly: string;
  elapsed_seconds: number;
  reasoning_trace: string | null;
  reconstructed_code: string | null;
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
  playgroundStatus: (signal?: AbortSignal) =>
    fetchJson<PlaygroundStatus>("/api/playground/status", signal),
  playgroundAnalyze: async (payload: PlaygroundAnalyzeRequest): Promise<PlaygroundResult> => {
    const res = await fetch("/api/playground/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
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
    return (await res.json()) as PlaygroundResult;
  },
};
