param(
    [int]$NumSamples = 6000,
    [int]$LlmWorkers = 20,
    [int]$CpuWorkers = 3,
    [string]$DockerCpus = "4",
    [string]$DockerMemory = "8g",
    [string]$GeneratorModel = "gpt-6-luna",
    [string]$ReconstructorModel = "gpt-6-luna",
    [string]$GeneratorEffort = "none",
    [string]$ReconstructorEffort = "medium",
    [switch]$RetryFailed,
    [switch]$ExportOnly
)

$ErrorActionPreference = "Stop"
$AuthFile = Join-Path $env:USERPROFILE ".codex\auth.json"
if (-not (Test-Path $AuthFile)) {
    throw "Codex auth.json not found at $AuthFile. Run 'codex login' first."
}

$OutDir = Join-Path (Get-Location) "output"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$ArgsList = @(
    "run", "--rm",
    "--cpus", "$DockerCpus",
    "--memory", "$DockerMemory",
    "-v", "${AuthFile}:/root/.codex/auth.json:ro",
    "-v", "${OutDir}:/workspace/output",
    "ghidra-re-dataset",
    "python", "-m", "scripts.run_pipeline",
    "--backend", "codex_cli",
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
