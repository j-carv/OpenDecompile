"""Centralized configuration for the Ghidra RE dataset pipeline."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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


class PipelineConfig(BaseSettings):
    """Runtime settings for compilation, Ghidra headless execution, and differential fuzzing."""

    model_config = SettingsConfigDict(
        env_prefix="GHIDRA_RE_",
        env_file=".env",
        extra="ignore",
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

    # LLM backend settings (OpenAI-compatible API or authenticated Codex CLI)
    llm_backend: LLMBackend = Field(
        default=LLMBackend.OPENAI_API,
        description="LLM backend: 'openai_api' (HTTP) or 'codex_cli' (ChatGPT subscription via codex exec).",
    )
    codex_cli_bin: str = Field(
        default="codex",
        description="Path or binary name of the OpenAI Codex CLI executable.",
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
    generator_reasoning_effort: str = Field(
        default="low",
        description="Codex CLI reasoning effort for source generation (none/low/medium/high).",
    )
    reconstructor_reasoning_effort: str = Field(
        default="medium",
        description="Codex CLI reasoning effort for reverse-engineering reconstruction.",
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

    @property
    def analyze_headless_path(self) -> Path:
        """Full path to Ghidra's analyzeHeadless executable."""
        return self.ghidra_install_dir / "support" / "analyzeHeadless"

    @property
    def total_fuzz_cases(self) -> int:
        """Total number of fuzzing test cases (deterministic + random)."""
        return self.fuzz_deterministic_cases + self.fuzz_random_cases
