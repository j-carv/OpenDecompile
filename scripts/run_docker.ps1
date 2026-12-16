param(
    [ValidateSet("codex_cli", "openrouter", "openai_api")]
    [string]$Backend = "codex_cli",
    [int]$NumSamples = 6000,
    [int]$LlmWorkers = 20,
    [int]$CpuWorkers = 3,
    [string]$DockerCpus = "4",
    [string]$DockerMemory = "8g",
    [string]$GeneratorModel = "gpt-6-luna",
    [string]$ReconstructorModel = "gpt-6-luna",
    [string]$GeneratorEffort = "none",
    [string]$ReconstructorEffort = "medium",
    [string]$OpenRouterApiKey = $env:OPENROUTER_API_KEY,
    [string]$LlmApiKey = $env:GHIDRA_RE_LLM_API_KEY,
    [string]$LlmBaseUrl = $env:GHIDRA_RE_LLM_BASE_URL,
    [switch]$RetryFailed,
    [switch]$ExportOnly
)

$ErrorActionPreference = "Stop"

$OutDir = Join-Path (Get-Location) "output"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$ArgsList = @(
    "run", "--rm",
    "--cpus", "$DockerCpus",
    "--memory", "$DockerMemory",
    "-v", "${OutDir}:/workspace/output"
)

if ($Backend -eq "codex_cli") {
    $AuthFile = Join-Path $env:USERPROFILE ".codex\auth.json"
    if (-not (Test-Path $AuthFile)) {
        throw "Codex auth.json not found at $AuthFile. Run 'codex login' first or use -Backend openrouter."
    }
    $ArgsList += @("-v", "${AuthFile}:/root/.codex/auth.json:ro")
}
elseif ($Backend -eq "openrouter") {
    if (-not $ExportOnly -and -not $OpenRouterApiKey) {
        throw "Set OPENROUTER_API_KEY env var or pass -OpenRouterApiKey 'sk-or-v1-...'"
    }
    if ($OpenRouterApiKey) {
        $ArgsList += @("-e", "OPENROUTER_API_KEY=$OpenRouterApiKey")
    }
}
elseif ($Backend -eq "openai_api") {
    if ($LlmApiKey) {
        $ArgsList += @("-e", "GHIDRA_RE_LLM_API_KEY=$LlmApiKey")
    }
    if ($LlmBaseUrl) {
        $ArgsList += @("-e", "GHIDRA_RE_LLM_BASE_URL=$LlmBaseUrl")
    }
}

$ArgsList += @(
    "ghidra-re-dataset",
    "python", "-m", "scripts.run_pipeline",
    "--backend", "$Backend",
    "--num-samples", "$NumSamples",
    "--llm-workers", "$LlmWorkers",
    "--cpu-workers", "$CpuWorkers",
    "--generator-model", "$GeneratorModel",
    "--reconstructor-model", "$ReconstructorModel",
    "--generator-effort", "$GeneratorEffort",
    "--reconstructor-effort", "$ReconstructorEffort",
    "--min-free-disk-gb", "5.0",
    "--output-dir", "/workspace/output"
)

if ($RetryFailed) {
    $ArgsList += "--retry-failed"
}
if ($ExportOnly) {
    $ArgsList += "--export-only"
}

& docker @ArgsList
