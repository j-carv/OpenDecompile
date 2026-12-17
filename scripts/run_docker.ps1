param(
    [ValidateSet("codex_cli", "openrouter", "openai_api", "opencode_cli", "opencode_zen")]
    [string]$Backend,
    [string]$Config,
    [int]$NumSamples,
    [int]$LlmWorkers,
    [int]$CpuWorkers,
    [double]$MinFreeDiskGb,
    [string]$DockerCpus = "4",
    [string]$DockerMemory = "8g",
    [string]$GeneratorModel,
    [string]$ReconstructorModel,
    [string]$GeneratorEffort,
    [string]$ReconstructorEffort,
    [string]$OpenRouterApiKey = $env:OPENROUTER_API_KEY,
    [string]$OpenCodeApiKey = $env:OPENCODE_API_KEY,
    [string]$LlmApiKey = $env:GHIDRA_RE_LLM_API_KEY,
    [string]$LlmBaseUrl = $env:GHIDRA_RE_LLM_BASE_URL,
    [string]$OutputDir = "output",
    [switch]$RetryFailed,
    [switch]$ExportOnly,
    [switch]$DryRun,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs
)

$ErrorActionPreference = "Stop"

$OutDir = Join-Path (Get-Location) $OutputDir
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$ArgsList = @(
    "run", "--rm",
    "--cpus", "$DockerCpus",
    "--memory", "$DockerMemory",
    "-v", "${OutDir}:/workspace/output"
)

$ConfigsDir = Join-Path (Get-Location) "configs"
if (Test-Path $ConfigsDir) {
    $ArgsList += @("-v", "${ConfigsDir}:/workspace/configs:ro")
}

$EnvFile = Join-Path (Get-Location) ".env"
if (Test-Path $EnvFile) {
    $ArgsList += @("--env-file", $EnvFile)
}

if ($Backend -eq "codex_cli") {
    $AuthFile = Join-Path $env:USERPROFILE ".codex\auth.json"
    if (-not $ExportOnly -and -not $DryRun -and -not (Test-Path $AuthFile)) {
        throw "Codex auth.json not found at $AuthFile. Run 'codex login' first or use -Backend openrouter."
    }
    if (Test-Path $AuthFile) {
        $ArgsList += @("-v", "${AuthFile}:/root/.codex/auth.json:ro")
    }
}
elseif ($Backend -eq "openrouter") {
    if (-not $ExportOnly -and -not $DryRun -and -not $OpenRouterApiKey -and -not (Test-Path $EnvFile)) {
        throw "Set OPENROUTER_API_KEY in .env/environment or pass -OpenRouterApiKey 'sk-or-v1-...'"
    }
}
elseif ($Backend -eq "opencode_cli") {
    $OcData = Join-Path $env:USERPROFILE ".local\share\opencode"
    $OcCfg = Join-Path $env:USERPROFILE ".config\opencode"
    if (Test-Path $OcData) {
        $ArgsList += @("-v", "${OcData}:/root/.local/share/opencode")
    }
    if (Test-Path $OcCfg) {
        $ArgsList += @("-v", "${OcCfg}:/root/.config/opencode:ro")
    }
}
elseif ($Backend -eq "opencode_zen") {
    if (-not $ExportOnly -and -not $DryRun -and -not $OpenCodeApiKey -and -not (Test-Path $EnvFile)) {
        throw "Set OPENCODE_API_KEY in .env/environment or pass -OpenCodeApiKey '...'"
    }
}

if ($OpenRouterApiKey) {
    $ArgsList += @("-e", "OPENROUTER_API_KEY=$OpenRouterApiKey")
}
if ($OpenCodeApiKey) {
    $ArgsList += @("-e", "OPENCODE_API_KEY=$OpenCodeApiKey")
}
if ($LlmApiKey) {
    $ArgsList += @("-e", "GHIDRA_RE_LLM_API_KEY=$LlmApiKey")
}
if ($LlmBaseUrl) {
    $ArgsList += @("-e", "GHIDRA_RE_LLM_BASE_URL=$LlmBaseUrl")
}
if ($env:HF_TOKEN) {
    $ArgsList += @("-e", "HF_TOKEN=$env:HF_TOKEN")
}

$ArgsList += @(
    "ghidra-re-dataset",
    "python", "-m", "scripts.run_pipeline",
    "--output-dir", "/workspace/output"
)

if ($PSBoundParameters.ContainsKey("Config")) { $ArgsList += @("--config", "$Config") }
if ($PSBoundParameters.ContainsKey("Backend")) { $ArgsList += @("--backend", "$Backend") }
if ($PSBoundParameters.ContainsKey("NumSamples")) { $ArgsList += @("--num-samples", "$NumSamples") }
if ($PSBoundParameters.ContainsKey("LlmWorkers")) { $ArgsList += @("--llm-workers", "$LlmWorkers") }
if ($PSBoundParameters.ContainsKey("CpuWorkers")) { $ArgsList += @("--cpu-workers", "$CpuWorkers") }
if ($PSBoundParameters.ContainsKey("MinFreeDiskGb")) { $ArgsList += @("--min-free-disk-gb", "$MinFreeDiskGb") }
if ($PSBoundParameters.ContainsKey("GeneratorModel")) { $ArgsList += @("--generator-model", "$GeneratorModel") }
if ($PSBoundParameters.ContainsKey("ReconstructorModel")) { $ArgsList += @("--reconstructor-model", "$ReconstructorModel") }
if ($PSBoundParameters.ContainsKey("GeneratorEffort")) { $ArgsList += @("--generator-effort", "$GeneratorEffort") }
if ($PSBoundParameters.ContainsKey("ReconstructorEffort")) { $ArgsList += @("--reconstructor-effort", "$ReconstructorEffort") }

if ($RetryFailed) { $ArgsList += "--retry-failed" }
if ($ExportOnly) { $ArgsList += "--export-only" }
if ($DryRun) { $ArgsList += "--dry-run" }
if ($ExtraArgs) { $ArgsList += $ExtraArgs }

& docker @ArgsList
