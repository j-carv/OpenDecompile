"""Centralized configuration for the Ghidra RE dataset pipeline."""

from __future__ import annotations

import json
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ReasoningEffort = Literal["none", "low", "medium", "high", "xhigh", "max"]


class Domain(StrEnum):
    """12 algorithmic & systems domains to prevent overfitting and cover real-world RE."""

    BINARY_PARSER = "binary_parser"
    DATA_STRUCTURES = "data_structures"
    CRYPTO = "crypto"
    MATH_DSP = "math_dsp"
    STATE_MACHINE = "state_machine"
    COMPRESSION = "compression"
    GRAPH_ALGORITHMS = "graph_algorithms"
    NETWORK_PROTOCOLS = "network_protocols"
    FILE_FORMATS = "file_formats"
    EMULATORS_VMS = "emulators_vms"
    OS_INTERNALS = "os_internals"
    OBFUSCATED_CONTROL_FLOW = "obfuscated_control_flow"


class Architecture(StrEnum):
    """Supported target binary architectures."""

    X86_64 = "x86_64"
    AARCH64 = "aarch64"


class OptLevel(StrEnum):
    """Supported compiler optimization flags."""

    O0 = "-O0"
    O1 = "-O1"
    OS = "-Os"
    O2 = "-O2"
    O3 = "-O3"


class CompilerToolchain(StrEnum):
    """Compiler backend used to build the target binary."""

    CLANG = "clang"
    GCC = "gcc"
    RUSTC = "rustc"
    ZIG = "zig"


class AbiKind(StrEnum):
    """ABI contract family for target_fn."""

    BUFFER = "buffer"
    MULTI_FN_CALLGRAPH = "multi_fn_callgraph"
    IO_VTABLE = "io_vtable"


class SourceLang(StrEnum):
    """Supported source languages."""

    C = "c"
    CPP = "cpp"
    RUST = "rust"
    ZIG = "zig"


class LLMBackend(StrEnum):
    """Supported LLM execution backends."""

    OPENAI_API = "openai_api"
    OPENROUTER = "openrouter"
    CODEX_CLI = "codex_cli"
    OPENCODE_CLI = "opencode_cli"
    OPENCODE_ZEN = "opencode_zen"


class DecompilerBackend(StrEnum):
    """Supported headless decompiler backends."""

    GHIDRA = "ghidra"
    RADARE2 = "radare2"
    ANGR = "angr"


def normalize_opt_level(value: str | OptLevel) -> OptLevel:
    """Accept optimization levels with or without a leading dash (e.g. 'O2' or '-O2')."""
    if isinstance(value, OptLevel):
        return value
    cleaned = value.strip()
    if not cleaned.startswith("-"):
        cleaned = f"-{cleaned}"
    cleaned = "-Os" if cleaned.lower() == "-os" else cleaned.upper()
    return OptLevel(cleaned)


def _parse_list_value(value: Any) -> Any:
    """Accept lists, JSON arrays, or comma-separated strings from env vars."""
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            return json.loads(stripped)
        return [item.strip() for item in stripped.split(",") if item.strip()]
    return value


class PipelineConfig(BaseSettings):
    """Runtime settings for compilation, Ghidra headless execution, and differential fuzzing."""

    model_config = SettingsConfigDict(
        env_prefix="GHIDRA_RE_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    # Run planning & execution defaults
    num_samples: int = Field(
        default=100,
        ge=1,
        description="Number of jobs to plan across domains, languages, architectures, and opt levels.",
    )
    start_index: int = Field(
        default=0,
        ge=0,
        description="Starting source index (useful for sharding across multiple machines/VMs).",
    )
    domains: Annotated[list[Domain], NoDecode] = Field(
        default_factory=lambda: list(Domain),
        min_length=1,
        description="Algorithmic domains to generate (comma-separated or JSON list in env).",
    )
    langs: Annotated[list[SourceLang], NoDecode] = Field(
        default_factory=lambda: list(SourceLang),
        min_length=1,
        description="Source languages to generate (c, cpp, rust, zig).",
    )
    archs: Annotated[list[Architecture], NoDecode] = Field(
        default_factory=lambda: [Architecture.X86_64, Architecture.AARCH64],
        min_length=1,
        description="Target architectures to compile (x86_64, aarch64).",
    )
    opt_levels: Annotated[list[OptLevel], NoDecode] = Field(
        default_factory=lambda: list(OptLevel),
        min_length=1,
        description="Compiler optimization levels (O0, O1, Os, O2, O3; leading dash optional).",
    )
    abi_kind: AbiKind = Field(
        default=AbiKind.MULTI_FN_CALLGRAPH,
        description="Default ABI contract family for generated target_fn modules.",
    )
    abi_kinds: Annotated[list[AbiKind], NoDecode] | None = Field(
        default=None,
        description="Optional list of ABI families to mix across sources (overrides abi_kind).",
    )
    workers: int = Field(
        default=8,
        ge=1,
        description="Default concurrency when llm_workers/cpu_workers are not set.",
    )
    llm_workers: int | None = Field(
        default=None,
        ge=1,
        description="Max concurrent LLM/Codex CLI calls (defaults to workers).",
    )
    cpu_workers: int | None = Field(
        default=None,
        ge=1,
        description="Max concurrent Ghidra/Compiler/Fuzzer tasks (defaults to min(3, workers)).",
    )
    output_dir: Path = Field(
        default=Path("output"),
        description="Directory for checkpoints.sqlite3, JSONL, and exported Parquet files.",
    )
    test_ratio: float = Field(
        default=0.1,
        ge=0.0,
        lt=1.0,
        description="Group-aware stratified test split ratio for Parquet export.",
    )
    retry_failed: bool = Field(
        default=False,
        description="Retry jobs previously recorded as failed in checkpoints.sqlite3.",
    )
    export_parquet: bool = Field(
        default=True,
        description="Export deduplicated Parquet/JSONL splits when the pipeline finishes.",
    )
    export_every: int = Field(
        default=0,
        ge=0,
        description="Auto-export a Parquet/JSONL snapshot every N newly verified samples (0 disables).",
    )
    max_repair_attempts: int = Field(
        default=0,
        ge=0,
        le=3,
        description="Optional failure-guided self-repair retries when reconstruction fails fuzzing/ASan.",
    )
    decompiler_backend: DecompilerBackend = Field(
        default=DecompilerBackend.GHIDRA,
        description="Headless decompiler backend: 'ghidra' (default), 'radare2', or 'angr'.",
    )
    corpus_dir: Path | None = Field(
        default=None,
        description="Optional directory of real-world C/C++/Rust/Zig files defining target_fn to seed the pipeline.",
    )
    enable_obfuscation: bool = Field(
        default=False,
        description="Apply deterministic C/C++ opaque-predicate obfuscation before compiling.",
    )
    push_to_hub: str | None = Field(
        default=None,
        description="Optional Hugging Face Hub dataset repo_id to upload exported Parquet files.",
    )
    hub_private: bool = Field(
        default=False,
        description="Create the Hugging Face Hub dataset repository as private when uploading.",
    )

    # Ghidra paths & execution limits
    ghidra_install_dir: Path = Field(
        default=Path("/opt/ghidra"),
        description="Root directory of the Ghidra installation.",
    )
    ghidra_scripts_dir: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parent / "ghidra_scripts",
        description="Directory containing Ghidra headless post-scripts.",
    )
    prompts_dir: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parent.parent / "prompts",
        description="Directory containing source generation and reconstruction prompt templates.",
    )
    ghidra_timeout_seconds: int = Field(
        default=180,
        ge=10,
        description="Hard timeout for a single analyzeHeadless invocation.",
    )
    ghidra_max_callee_depth: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Maximum depth of internal helper functions to decompile alongside target_fn.",
    )

    # LLM backend settings (OpenAI-compatible API, OpenRouter, Codex CLI, or OpenCode CLI/Zen)
    llm_backend: LLMBackend = Field(
        default=LLMBackend.OPENAI_API,
        description="LLM backend: 'openai_api', 'openrouter', 'codex_cli', 'opencode_cli', or 'opencode_zen'.",
    )
    codex_cli_bin: str = Field(
        default="codex",
        description="Path or binary name of the OpenAI Codex CLI executable.",
    )
    opencode_cli_bin: str = Field(
        default="opencode",
        description="Path or binary name of the OpenCode CLI executable.",
    )
    opencode_zen_base_url: str = Field(
        default="https://opencode.ai/zen/v1",
        description="Base URL for OpenCode Zen OpenAI-compatible chat completions API.",
    )
    opencode_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "opencode_api_key",
            "GHIDRA_RE_OPENCODE_API_KEY",
            "OPENCODE_API_KEY",
        ),
        description="Optional OpenCode Zen API key (free-tier CLI models work without a paid key).",
    )
    llm_base_url: str = Field(
        default="https://api.openai.com/v1",
        description="Base URL for OpenAI-compatible chat completions API.",
    )
    llm_api_key: str = Field(
        default="",
        description="API key for the LLM provider (set via GHIDRA_RE_LLM_API_KEY).",
    )
    openrouter_base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        description="Base URL for the OpenRouter chat completions API.",
    )
    openrouter_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "openrouter_api_key",
            "GHIDRA_RE_OPENROUTER_API_KEY",
            "OPENROUTER_API_KEY",
        ),
        description="OpenRouter API key (set via GHIDRA_RE_OPENROUTER_API_KEY or OPENROUTER_API_KEY).",
    )
    openrouter_site_url: str = Field(
        default="https://github.com/j-carv/OpenDecompile",
        description="HTTP-Referer header sent to OpenRouter for app attribution.",
    )
    openrouter_app_name: str = Field(
        default="OpenDecompile",
        description="X-Title header sent to OpenRouter for app attribution.",
    )
    generator_model: str = Field(
        default="gpt-6-luna",
        description="Model name used to generate canonical C/C++/Rust/Zig source modules.",
    )
    reconstructor_model: str = Field(
        default="gpt-6-luna",
        description="Model name used to generate reasoning traces and reconstructed code.",
    )
    generator_reasoning_effort: ReasoningEffort = Field(
        default="low",
        description="Reasoning effort for source generation (none/low/medium/high/xhigh/max; used by codex_cli and openrouter).",
    )
    reconstructor_reasoning_effort: ReasoningEffort = Field(
        default="medium",
        description="Reasoning effort for reverse-engineering reconstruction (none/low/medium/high/xhigh/max; used by codex_cli and openrouter).",
    )
    llm_timeout_seconds: float = Field(default=180.0, gt=5.0)
    llm_max_retries: int = Field(default=3, ge=1, le=8)
    codex_rate_limit_cooldown_seconds: float = Field(
        default=60.0,
        ge=5.0,
        description="Base cooldown in seconds when Codex CLI hits a temporary usage/rate limit.",
    )
    codex_max_rate_limit_waits: int = Field(
        default=10,
        ge=1,
        le=60,
        description="Maximum consecutive rate-limit cooldown waits before failing a job.",
    )

    # Disk safety guard
    min_free_disk_gb: float = Field(
        default=5.0,
        ge=1.0,
        description="Stop scheduling new jobs if free disk space drops below this threshold (GB).",
    )

    # Compiler & cross-execution settings
    c_compiler_x86_64: str = Field(default="clang")
    c_compiler_x86_64_gcc: str = Field(default="gcc")
    c_compiler_aarch64: str = Field(default="aarch64-linux-gnu-gcc")
    cpp_compiler_x86_64: str = Field(default="clang++")
    cpp_compiler_x86_64_gcc: str = Field(default="g++")
    cpp_compiler_aarch64: str = Field(default="aarch64-linux-gnu-g++")
    rust_compiler: str = Field(default="rustc")
    zig_compiler: str = Field(default="zig")
    qemu_aarch64_bin: str = Field(default="qemu-aarch64")
    aarch64_sysroot: Path = Field(default=Path("/usr/aarch64-linux-gnu"))
    compile_timeout_seconds: int = Field(default=60, ge=5)
    omit_frame_pointer: bool = Field(
        default=False,
        description="Pass -fomit-frame-pointer when compiling C/C++ for harder, realistic binaries.",
    )
    enable_lto: bool = Field(
        default=False,
        description="Pass -flto when compiling C/C++ for aggressive cross-function optimization.",
    )
    extra_c_flags: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Additional C/C++ compiler flags (comma-separated or JSON list in env).",
    )

    # Anti-triviality quality gate (applied after Ghidra extraction)
    min_disasm_instructions: int = Field(
        default=35,
        ge=1,
        description="Minimum machine instructions in target_fn disassembly to reject trivial samples.",
    )
    min_pseudo_c_lines: int = Field(
        default=18,
        ge=1,
        description="Minimum non-empty lines of Ghidra pseudo-C to reject trivial samples.",
    )
    min_branch_instructions: int = Field(
        default=3,
        ge=0,
        description="Minimum conditional/branch instructions to ensure non-trivial control flow.",
    )

    # Differential fuzzer oracle settings
    fuzz_deterministic_cases: int = Field(default=200, ge=1)
    fuzz_random_cases: int = Field(default=1800, ge=0)
    fuzz_seed: int = Field(default=0x5EED_C0DE_2026_0001)
    fuzz_max_input_bytes: int = Field(default=1024, ge=16)
    fuzz_max_output_bytes: int = Field(default=4096, ge=64)
    fuzz_case_timeout_seconds: float = Field(default=2.0, gt=0.1)
    fuzz_batch_timeout_seconds: float = Field(default=30.0, gt=1.0)
    fuzz_memory_limit_mb: int = Field(default=512, ge=64)

    @field_validator("domains", "langs", "archs", "abi_kinds", "extra_c_flags", mode="before")
    @classmethod
    def _coerce_list_fields(cls, value: Any) -> Any:
        if value is None:
            return None
        return _parse_list_value(value)

    @field_validator("opt_levels", mode="before")
    @classmethod
    def _coerce_opt_levels(cls, value: Any) -> Any:
        parsed = _parse_list_value(value)
        if isinstance(parsed, list):
            return [normalize_opt_level(item) for item in parsed]
        return parsed

    @property
    def analyze_headless_path(self) -> Path:
        """Full path to Ghidra's analyzeHeadless executable."""
        return self.ghidra_install_dir / "support" / "analyzeHeadless"

    @property
    def total_fuzz_cases(self) -> int:
        """Total number of fuzzing test cases (deterministic + random)."""
        return self.fuzz_deterministic_cases + self.fuzz_random_cases

    @property
    def resolved_abi_kinds(self) -> list[AbiKind]:
        """Effective list of ABI kinds to cycle through during job planning."""
        return list(self.abi_kinds) if self.abi_kinds else [self.abi_kind]

    @property
    def resolved_llm_workers(self) -> int:
        """Effective concurrent LLM worker limit."""
        return self.llm_workers if self.llm_workers is not None else self.workers

    @property
    def resolved_cpu_workers(self) -> int:
        """Effective concurrent CPU worker limit."""
        return self.cpu_workers if self.cpu_workers is not None else min(3, max(1, self.workers))

    def redacted_summary_rows(self) -> list[tuple[str, str]]:
        """Return human-readable (setting, value) rows with API keys masked."""

        def _mask(secret: str) -> str:
            return "***set***" if secret else "(not set)"

        return [
            ("LLM Backend", self.llm_backend.value),
            (
                "Generator Model",
                f"{self.generator_model} (effort={self.generator_reasoning_effort})",
            ),
            (
                "Reconstructor Model",
                f"{self.reconstructor_model} (effort={self.reconstructor_reasoning_effort})",
            ),
            ("LLM Base URL", self.llm_base_url),
            ("OpenRouter Base URL", self.openrouter_base_url),
            ("LLM API Key", _mask(self.llm_api_key)),
            ("OpenRouter API Key", _mask(self.openrouter_api_key)),
            ("Samples / Start Index", f"{self.num_samples} (start={self.start_index})"),
            (
                "Domains",
                f"all ({len(self.domains)})"
                if len(self.domains) == len(Domain)
                else ", ".join(d.value for d in self.domains),
            ),
            ("Languages", ", ".join(lang.value for lang in self.langs)),
            ("Architectures", ", ".join(a.value for a in self.archs)),
            ("Opt Levels", ", ".join(o.value for o in self.opt_levels)),
            ("ABI Kind(s)", ", ".join(a.value for a in self.resolved_abi_kinds)),
            (
                "Workers (LLM / CPU)",
                f"{self.resolved_llm_workers} / {self.resolved_cpu_workers} (base={self.workers})",
            ),
            (
                "Quality Gate",
                f"disasm>={self.min_disasm_instructions}, "
                f"pseudo_c>={self.min_pseudo_c_lines}, "
                f"branches>={self.min_branch_instructions}",
            ),
            (
                "Fuzzer Oracle",
                f"{self.total_fuzz_cases} cases "
                f"({self.fuzz_deterministic_cases} det + {self.fuzz_random_cases} rand), "
                f"seed={hex(self.fuzz_seed)}, mem={self.fuzz_memory_limit_mb} MB",
            ),
            (
                "Timeouts (s)",
                f"llm={self.llm_timeout_seconds:g} (retries={self.llm_max_retries}), "
                f"compile={self.compile_timeout_seconds}, "
                f"ghidra={self.ghidra_timeout_seconds}, "
                f"fuzz_batch={self.fuzz_batch_timeout_seconds:g}",
            ),
            ("Min Free Disk", f"{self.min_free_disk_gb:.1f} GB"),
            ("Output Dir", str(self.output_dir)),
            (
                "Export / Hub",
                f"parquet={self.export_parquet}, test_ratio={self.test_ratio:g}, "
                f"push_to_hub={self.push_to_hub or '(none)'}"
                + (" (private)" if self.push_to_hub and self.hub_private else ""),
            ),
            ("Retry Failed", str(self.retry_failed)),
        ]


class _DictSettingsSource(PydanticBaseSettingsSource):
    """Settings source backed by an in-memory dictionary (used for TOML config files)."""

    def __init__(self, settings_cls: type[BaseSettings], data: dict[str, Any]) -> None:
        super().__init__(settings_cls)
        self._data = data

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        _ = field
        return self._data.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(self._data)


def load_config(
    config_path: Path | str | None = None,
    *,
    cli_overrides: dict[str, Any] | None = None,
    env_file: Path | str | None = ".env",
) -> PipelineConfig:
    """Load PipelineConfig with precedence: CLI overrides > env > .env > TOML file > defaults."""
    toml_data: dict[str, Any] = {}
    if config_path is not None:
        path = Path(config_path)
        if not path.is_file():
            raise FileNotFoundError(f"Config file not found: {path}")
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        unknown = sorted(set(raw) - set(PipelineConfig.model_fields))
        if unknown:
            raise ValueError(
                f"Unknown config key(s) in {path}: {', '.join(unknown)}. "
                "Keys must match flat PipelineConfig field names (see README.md)."
            )
        toml_data = raw

    overrides = {k: v for k, v in (cli_overrides or {}).items() if v is not None}

    class _LayeredPipelineConfig(PipelineConfig):
        model_config = SettingsConfigDict(
            env_prefix="GHIDRA_RE_",
            env_file=env_file,
            extra="ignore",
            populate_by_name=True,
        )

        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            _ = file_secret_settings
            if toml_data:
                return (
                    init_settings,
                    env_settings,
                    dotenv_settings,
                    _DictSettingsSource(settings_cls, toml_data),
                )
            return (init_settings, env_settings, dotenv_settings)

    return _LayeredPipelineConfig(**overrides)
