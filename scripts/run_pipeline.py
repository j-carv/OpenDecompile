"""Asynchronous pipeline orchestrator with SQLite checkpointing and Rich live telemetry."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import shutil
import signal
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn
from rich.table import Table

from src.compiler import CompilationError, compile_source_to_so
from src.config import (
    AbiKind,
    Architecture,
    CompilerToolchain,
    DecompilerBackend,
    Domain,
    LLMBackend,
    OptLevel,
    PipelineConfig,
    SourceLang,
    load_config,
    normalize_opt_level,
)
from src.corpus_seeder import load_corpus_seeds
from src.decompiler_backends import DecompilerProtocol, create_decompiler
from src.exporter import (
    CheckpointStore,
    DatasetRecord,
    compute_sample_id,
    export_dataset_to_parquet,
    export_records_to_jsonl,
    push_dataset_to_hub,
)
from src.fuzzer_oracle import FuzzerOracle
from src.generator import SourceGenerator
from src.ghidra_runner import GhidraError, evaluate_complexity_gate
from src.llm_client import AsyncLLMClient, LLMClientError
from src.obfuscator import obfuscate_c_source
from src.reconstructor import CodeReconstructor


@dataclass(frozen=True, slots=True)
class PipelineJob:
    """Single unit of work in the dataset generation pipeline."""

    job_key: str
    source_group_id: str
    sample_index: int
    domain: Domain
    source_lang: SourceLang
    compiler: CompilerToolchain
    arch: Architecture
    opt_level: OptLevel
    abi_kind: AbiKind = AbiKind.MULTI_FN_CALLGRAPH


@dataclass(slots=True)
class LiveMetrics:
    """Mutable counters displayed in the live Rich dashboard."""

    total_jobs: int
    skipped_cached: int = 0
    verified: int = 0
    failed_generate: int = 0
    failed_compile: int = 0
    failed_ghidra: int = 0
    failed_trivial: int = 0
    failed_reconstruct: int = 0
    failed_fuzz: int = 0
    failed_asan: int = 0
    disk_stopped: bool = False
    free_disk_gb: float = 0.0

    @property
    def attempted_fuzz(self) -> int:
        return self.verified + self.failed_fuzz + self.failed_asan

    @property
    def fuzz_pass_rate(self) -> float:
        denom = self.attempted_fuzz
        return (100.0 * self.verified / denom) if denom > 0 else 0.0


def get_free_disk_gb(path: Path) -> float:
    """Return free disk space in gigabytes for the filesystem containing path."""
    target = path if path.exists() else path.parent
    usage = shutil.disk_usage(target)
    return usage.free / (1024**3)


def _toolchains_for(lang: SourceLang, arch: Architecture) -> list[CompilerToolchain]:
    if lang in (SourceLang.C, SourceLang.CPP):
        if arch == Architecture.X86_64:
            return [CompilerToolchain.CLANG, CompilerToolchain.GCC]
        return [CompilerToolchain.GCC]
    if lang == SourceLang.RUST:
        return [CompilerToolchain.RUSTC]
    return [CompilerToolchain.ZIG]


def build_job_plan(
    *,
    num_samples: int,
    domains: list[Domain],
    langs: list[SourceLang],
    archs: list[Architecture],
    opt_levels: list[OptLevel],
    start_index: int = 0,
    abi_kind: AbiKind = AbiKind.MULTI_FN_CALLGRAPH,
    abi_kinds: list[AbiKind] | None = None,
) -> list[PipelineJob]:
    """Build a balanced job plan multiplying each unique algorithm across arch x compiler x opt."""
    jobs: list[PipelineJob] = []
    source_combos = [(domain, lang) for domain in domains for lang in langs]
    abis = abi_kinds if abi_kinds else [abi_kind]

    source_idx = start_index
    while len(jobs) < num_samples:
        domain, lang = source_combos[source_idx % len(source_combos)]
        chosen_abi = abis[source_idx % len(abis)]
        source_group_id = f"v2_src{source_idx:05d}_{domain.value}_{lang.value}"
        for arch in archs:
            for tc in _toolchains_for(lang, arch):
                for opt in opt_levels:
                    if len(jobs) >= num_samples:
                        break
                    job_key = f"{source_group_id}_{arch.value}_{tc.value}_{opt.value.lstrip('-')}"
                    jobs.append(
                        PipelineJob(
                            job_key=job_key,
                            source_group_id=source_group_id,
                            sample_index=source_idx,
                            domain=domain,
                            source_lang=lang,
                            compiler=tc,
                            arch=arch,
                            opt_level=opt,
                            abi_kind=chosen_abi,
                        )
                    )
        source_idx += 1
    return jobs


def _render_dashboard(metrics: LiveMetrics, progress: Progress) -> Panel:
    table = Table(show_header=True, header_style="bold cyan", expand=True)
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")

    table.add_row("Total Planned Jobs", str(metrics.total_jobs))
    table.add_row("Resumed (Already Verified)", str(metrics.skipped_cached))
    table.add_row("Newly Verified", f"[green]{metrics.verified}[/green]")
    table.add_row("Fuzzer Pass Rate", f"[bold green]{metrics.fuzz_pass_rate:.1f}%[/bold green]")
    table.add_row("Fail: Source Generation", str(metrics.failed_generate))
    table.add_row("Fail: Compilation", str(metrics.failed_compile))
    table.add_row("Fail: Ghidra Decompile", str(metrics.failed_ghidra))
    table.add_row("Fail: Complexity Gate (Trivial)", str(metrics.failed_trivial))
    table.add_row("Fail: Reconstruction", str(metrics.failed_reconstruct))
    table.add_row("Fail: Differential Mismatch", str(metrics.failed_fuzz))
    table.add_row("Fail: ASan / UBSan / Crash", f"[red]{metrics.failed_asan}[/red]")
    disk_color = "red" if metrics.disk_stopped else "green"
    table.add_row("Free Disk Space", f"[{disk_color}]{metrics.free_disk_gb:.2f} GB[/{disk_color}]")

    layout = Table.grid(expand=True)
    layout.add_row(progress)
    layout.add_row(table)
    return Panel(layout, title="ghidra-re-dataset Pipeline", border_style="blue")


async def execute_job(
    job: PipelineJob,
    *,
    generator: SourceGenerator,
    reconstructor: CodeReconstructor,
    ghidra_runner: DecompilerProtocol,
    fuzzer_oracle: FuzzerOracle,
    store: CheckpointStore,
    config: PipelineConfig,
    metrics: LiveMetrics,
    lock: asyncio.Lock,
    source_locks: dict[str, asyncio.Lock],
    llm_semaphore: asyncio.Semaphore,
    cpu_semaphore: asyncio.Semaphore,
) -> None:
    """Run the full generate (cached per source_group_id) -> compile -> ghidra -> reconstruct -> fuzz cycle."""

    def _mark_stage(stage: str) -> None:
        store.record_running(
            job_key=job.job_key,
            domain=job.domain.value,
            source_lang=job.source_lang.value,
            arch=job.arch.value,
            opt_level=job.opt_level.value,
            stage=stage,
        )

    # Stage 1: Canonical Source Generation (reused across all arch x opt variants)
    async with lock:
        group_lock = source_locks.setdefault(job.source_group_id, asyncio.Lock())

    async with group_lock:
        source_code = store.get_cached_source(job.source_group_id)
        if source_code is None:
            _mark_stage("generate")
            try:
                async with llm_semaphore:
                    generated = await generator.generate(
                        domain=job.domain,
                        source_lang=job.source_lang,
                        abi_kind=job.abi_kind,
                        sample_index=job.sample_index,
                    )
                source_code = generated.source_code
                store.save_cached_source(
                    source_group_id=job.source_group_id,
                    domain=job.domain.value,
                    source_lang=job.source_lang.value,
                    source_code=source_code,
                )
            except (LLMClientError, ValueError, RuntimeError) as exc:
                store.record_failure(
                    job_key=job.job_key,
                    domain=job.domain.value,
                    source_lang=job.source_lang.value,
                    arch=job.arch.value,
                    opt_level=job.opt_level.value,
                    stage="generate",
                    message=str(exc),
                )
                async with lock:
                    metrics.failed_generate += 1
                return

    with tempfile.TemporaryDirectory(prefix=f"pipe_{job.job_key}_") as tmp_str:
        work_dir = Path(tmp_str)

        # Stage 2 & 3: Compile + Strip + Headless Decompile (bounded by cpu_semaphore)
        async with cpu_semaphore:
            _mark_stage("compile")
            compile_code = (
                obfuscate_c_source(source_code, seed_key=job.job_key)
                if config.enable_obfuscation and job.source_lang in (SourceLang.C, SourceLang.CPP)
                else source_code
            )
            try:
                artifact = await asyncio.to_thread(
                    compile_source_to_so,
                    compile_code,
                    work_dir / "build",
                    source_lang=job.source_lang,
                    arch=job.arch,
                    opt_level=job.opt_level,
                    compiler_toolchain=job.compiler,
                    config=config,
                )
            except (CompilationError, RuntimeError) as exc:
                store.record_failure(
                    job_key=job.job_key,
                    domain=job.domain.value,
                    source_lang=job.source_lang.value,
                    arch=job.arch.value,
                    opt_level=job.opt_level.value,
                    stage="compile",
                    message=str(exc),
                )
                async with lock:
                    metrics.failed_compile += 1
                return

            _mark_stage("ghidra")
            try:
                decomp = await asyncio.to_thread(
                    ghidra_runner.decompile_function,
                    artifact.stripped_so,
                    artifact.entry_offset,
                )
            except (GhidraError, RuntimeError) as exc:
                store.record_failure(
                    job_key=job.job_key,
                    domain=job.domain.value,
                    source_lang=job.source_lang.value,
                    arch=job.arch.value,
                    opt_level=job.opt_level.value,
                    stage="ghidra",
                    message=str(exc),
                )
                async with lock:
                    metrics.failed_ghidra += 1
                return

        # Stage 3b: Anti-Triviality Complexity Gate
        complexity = evaluate_complexity_gate(decomp, config)
        if not complexity.passed:
            store.record_failure(
                job_key=job.job_key,
                domain=job.domain.value,
                source_lang=job.source_lang.value,
                arch=job.arch.value,
                opt_level=job.opt_level.value,
                stage="trivial",
                message=complexity.reason,
            )
            async with lock:
                metrics.failed_trivial += 1
            return

        # Stage 4 & 5: Semantic Reconstruction + Differential Fuzzing (with optional self-repair)
        repair_feedback: str | None = None
        previous_code: str | None = None
        reconstructed = None
        fuzz_result = None
        total_attempts = 1 + config.max_repair_attempts

        for attempt in range(total_attempts):
            _mark_stage("reconstruct")
            try:
                async with llm_semaphore:
                    reconstructed = await reconstructor.reconstruct(
                        decomp,
                        source_lang=job.source_lang,
                        arch=job.arch,
                        opt_level=job.opt_level,
                        repair_feedback=repair_feedback,
                        previous_code=previous_code,
                    )
            except (LLMClientError, ValueError, RuntimeError) as exc:
                store.record_failure(
                    job_key=job.job_key,
                    domain=job.domain.value,
                    source_lang=job.source_lang.value,
                    arch=job.arch.value,
                    opt_level=job.opt_level.value,
                    stage="reconstruct",
                    message=str(exc),
                )
                async with lock:
                    metrics.failed_reconstruct += 1
                return

            async with cpu_semaphore:
                _mark_stage("fuzz")
                fuzz_result = await asyncio.to_thread(
                    fuzzer_oracle.verify,
                    artifact.unstripped_so,
                    reconstructed.reconstructed_code,
                    original_arch=job.arch,
                    reconstructed_lang=job.source_lang,
                )

            if fuzz_result.passed and fuzz_result.asan_ubsan_clean:
                break

            if attempt + 1 < total_attempts:
                repair_feedback = fuzz_result.failure_reason or "Differential fuzzing failed"
                previous_code = reconstructed.reconstructed_code
                continue

            stage = "asan" if not fuzz_result.asan_ubsan_clean else "fuzz"
            store.record_failure(
                job_key=job.job_key,
                domain=job.domain.value,
                source_lang=job.source_lang.value,
                arch=job.arch.value,
                opt_level=job.opt_level.value,
                stage=stage,
                message=fuzz_result.failure_reason or "Differential fuzzing failed",
            )
            async with lock:
                if stage == "asan":
                    metrics.failed_asan += 1
                else:
                    metrics.failed_fuzz += 1
            return

        assert reconstructed is not None and fuzz_result is not None

        record = DatasetRecord(
            id=compute_sample_id(
                decomp.decompiled_c,
                job.arch.value,
                job.opt_level.value,
                artifact.compiler.value,
            ),
            source_group_id=job.source_group_id,
            domain=job.domain.value,
            source_lang=job.source_lang.value,
            compiler=artifact.compiler.value,
            arch=job.arch.value,
            opt_level=job.opt_level.value,
            abi_kind=job.abi_kind.value,
            num_functions=1 + len(decomp.called_functions),
            ghidra_pseudo_c=decomp.decompiled_c,
            disassembly=decomp.disassembly,
            reasoning_trace=reconstructed.reasoning_trace,
            reconstructed_code=reconstructed.reconstructed_code,
            original_code=source_code,
            fuzz_tests_passed=fuzz_result.tests_passed,
            asan_ubsan_clean=fuzz_result.asan_ubsan_clean,
            disasm_instructions=complexity.disasm_instructions,
            branch_count=complexity.branch_count,
            difficulty=complexity.difficulty,
        )
        store.record_success(job.job_key, record)
        async with lock:
            metrics.verified += 1


def build_config_from_args(args: argparse.Namespace) -> PipelineConfig:
    """Resolve PipelineConfig from --config TOML, .env, env vars, and explicit CLI flags."""
    overrides: dict[str, Any] = {
        "llm_backend": args.backend,
        "generator_model": args.generator_model or args.model,
        "reconstructor_model": args.reconstructor_model or args.model,
        "generator_reasoning_effort": args.generator_effort,
        "reconstructor_reasoning_effort": args.reconstructor_effort,
        "min_free_disk_gb": args.min_free_disk_gb,
        "num_samples": args.num_samples,
        "start_index": args.start_index,
        "domains": args.domains,
        "langs": args.langs,
        "archs": args.archs,
        "opt_levels": args.opt_levels,
        "abi_kind": args.abi_kind,
        "abi_kinds": args.abi_kinds,
        "workers": args.workers,
        "llm_workers": args.llm_workers,
        "cpu_workers": args.cpu_workers,
        "output_dir": args.output_dir,
        "test_ratio": args.test_ratio,
        "retry_failed": args.retry_failed,
        "export_parquet": args.export_parquet,
        "export_every": args.export_every,
        "max_repair_attempts": args.max_repair_attempts,
        "decompiler_backend": args.decompiler,
        "corpus_dir": args.corpus_dir,
        "enable_obfuscation": args.obfuscate,
        "push_to_hub": args.push_to_hub,
        "hub_private": args.hub_private,
    }
    return load_config(args.config, cli_overrides=overrides)


def run_preflight_checks(config: PipelineConfig, output_dir: Path) -> list[tuple[str, bool, str]]:
    """Verify Ghidra, required compilers/QEMU, disk space, and LLM credentials before running."""
    checks: list[tuple[str, bool, str]] = []

    ghidra_bin = config.analyze_headless_path
    ghidra_ok = ghidra_bin.is_file() and os.access(ghidra_bin, os.X_OK)
    checks.append(("Ghidra analyzeHeadless", ghidra_ok, str(ghidra_bin)))

    # Required compiler binaries for selected langs x archs
    required_bins: list[tuple[str, str]] = []
    if SourceLang.C in config.langs:
        if Architecture.X86_64 in config.archs:
            required_bins.append(("C (x86_64 clang)", config.c_compiler_x86_64))
            required_bins.append(("C (x86_64 gcc)", config.c_compiler_x86_64_gcc))
        if Architecture.AARCH64 in config.archs:
            required_bins.append(("C (aarch64)", config.c_compiler_aarch64))
    if SourceLang.CPP in config.langs:
        if Architecture.X86_64 in config.archs:
            required_bins.append(("C++ (x86_64 clang++)", config.cpp_compiler_x86_64))
            required_bins.append(("C++ (x86_64 g++)", config.cpp_compiler_x86_64_gcc))
        if Architecture.AARCH64 in config.archs:
            required_bins.append(("C++ (aarch64)", config.cpp_compiler_aarch64))
    if SourceLang.RUST in config.langs:
        required_bins.append(("Rust (rustc)", config.rust_compiler))
    if SourceLang.ZIG in config.langs:
        required_bins.append(("Zig", config.zig_compiler))
    if Architecture.AARCH64 in config.archs:
        required_bins.append(("QEMU aarch64", config.qemu_aarch64_bin))

    for label, binary in required_bins:
        resolved = shutil.which(binary)
        checks.append((label, resolved is not None, resolved or f"not found on PATH ({binary})"))

    free_gb = get_free_disk_gb(output_dir)
    checks.append(
        (
            "Free disk space",
            free_gb >= config.min_free_disk_gb,
            f"{free_gb:.2f} GB (min {config.min_free_disk_gb:.1f} GB)",
        )
    )

    if config.llm_backend == LLMBackend.OPENROUTER:
        key_ok = bool(config.openrouter_api_key or os.environ.get("OPENROUTER_API_KEY"))
        checks.append(
            ("OpenRouter API key", key_ok, "configured" if key_ok else "missing OPENROUTER_API_KEY")
        )
    elif config.llm_backend == LLMBackend.OPENAI_API:
        key_ok = bool(config.llm_api_key)
        checks.append(
            (
                "OpenAI-compatible API key",
                key_ok,
                f"configured ({config.llm_base_url})"
                if key_ok
                else "missing GHIDRA_RE_LLM_API_KEY",
            )
        )
    else:
        codex_path = shutil.which(config.codex_cli_bin)
        checks.append(
            (
                "Codex CLI",
                codex_path is not None,
                codex_path or f"not found ({config.codex_cli_bin})",
            )
        )

    return checks


def _render_config_summary(
    config: PipelineConfig,
    *,
    config_path: Path | None,
    total_jobs: int,
    already_verified: int,
    pending: int,
    free_disk_gb: float,
) -> Panel:
    """Build a Rich panel displaying the resolved configuration (with secrets masked)."""
    table = Table(show_header=True, header_style="bold cyan", expand=True)
    table.add_column("Setting", style="bold")
    table.add_column("Resolved Value")
    if config_path is not None:
        table.add_row("Config File", str(config_path))
    for key, value in config.redacted_summary_rows():
        table.add_row(key, value)
    table.add_section()
    table.add_row("Planned Jobs", str(total_jobs))
    table.add_row("Already Verified", str(already_verified))
    table.add_row("Pending Jobs", str(pending))
    table.add_row(
        "Free Disk Space",
        f"{free_disk_gb:.2f} GB (min={config.min_free_disk_gb:.1f} GB)",
    )
    return Panel(table, title="Resolved Configuration (Dry Run)", border_style="cyan")


async def run_pipeline(args: argparse.Namespace) -> None:
    """Coordinate concurrent worker execution, checkpointing, and Parquet export."""
    console = Console()
    config = build_config_from_args(args)

    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    store = CheckpointStore(output_dir / "checkpoints.sqlite3")

    if args.export_only:
        verified_records = store.load_verified_records()
        console.print(
            f"[bold cyan]Export-only mode:[/bold cyan] {len(verified_records)} verified records found."
        )
        if verified_records:
            export_records_to_jsonl(verified_records, output_dir / "verified_samples.jsonl")
            summary = export_dataset_to_parquet(
                verified_records, output_dir, test_ratio=config.test_ratio
            )
            console.print(
                f"[bold green]Exported Parquet:[/bold green] "
                f"{summary.deduplicated_records} unique records "
                f"(train={summary.train_count}, test={summary.test_count})"
            )
            if config.push_to_hub:
                readme = Path(__file__).resolve().parent.parent / "dataset_card" / "README.md"
                push_dataset_to_hub(
                    output_dir,
                    config.push_to_hub,
                    readme_path=readme,
                    private=config.hub_private,
                )
                console.print(f"[bold green]Uploaded to HF Hub:[/bold green] {config.push_to_hub}")
        return

    if args.check:
        results = run_preflight_checks(config, output_dir)
        table = Table(title="Pre-flight Checks", show_header=True, header_style="bold cyan")
        table.add_column("Check", style="bold")
        table.add_column("Status")
        table.add_column("Detail")
        all_ok = True
        for name, ok, detail in results:
            if not ok:
                all_ok = False
            table.add_row(name, "[green]OK[/green]" if ok else "[red]MISSING[/red]", detail)
        console.print(table)
        if not all_ok:
            sys.exit(1)
        return

    jobs = build_job_plan(
        num_samples=config.num_samples,
        domains=list(config.domains),
        langs=list(config.langs),
        archs=list(config.archs),
        opt_levels=list(config.opt_levels),
        start_index=config.start_index,
        abi_kind=config.abi_kind,
        abi_kinds=config.resolved_abi_kinds,
    )

    metrics = LiveMetrics(
        total_jobs=len(jobs),
        free_disk_gb=get_free_disk_gb(output_dir),
    )
    pending_jobs: list[PipelineJob] = []
    for job in jobs:
        status = store.get_status(job.job_key)
        if status == "verified":
            metrics.skipped_cached += 1
        elif status == "failed" and not config.retry_failed:
            continue
        else:
            pending_jobs.append(job)

    if args.dry_run:
        console.print(
            _render_config_summary(
                config,
                config_path=args.config,
                total_jobs=len(jobs),
                already_verified=metrics.skipped_cached,
                pending=len(pending_jobs),
                free_disk_gb=metrics.free_disk_gb,
            )
        )
        return

    stale_cleared = store.clear_stale_running()
    if stale_cleared:
        console.print(
            f"[yellow]Cleared {stale_cleared} stale in-flight row(s) from a previous run.[/yellow]"
        )

    if config.corpus_dir is not None:
        seeds = load_corpus_seeds(config.corpus_dir, langs=list(config.langs))
        seeded = 0
        for job in pending_jobs:
            matching = [s for s in seeds if s.source_lang == job.source_lang]
            if not matching:
                continue
            if store.get_cached_source(job.source_group_id) is None:
                seed = matching[job.sample_index % len(matching)]
                store.save_cached_source(
                    source_group_id=job.source_group_id,
                    domain=job.domain.value,
                    source_lang=job.source_lang.value,
                    source_code=seed.source_code,
                )
                seeded += 1
        console.print(
            f"[cyan]Corpus seeder:[/cyan] loaded {len(seeds)} file(s) from {config.corpus_dir}, "
            f"seeded {seeded} source group(s)."
        )

    ghidra_runner = create_decompiler(config)
    fuzzer_oracle = FuzzerOracle(config)
    llm_workers = config.resolved_llm_workers
    cpu_workers = config.resolved_cpu_workers
    job_semaphore = asyncio.Semaphore(max(llm_workers, cpu_workers))
    llm_semaphore = asyncio.Semaphore(llm_workers)
    cpu_semaphore = asyncio.Semaphore(cpu_workers)
    metrics_lock = asyncio.Lock()
    export_lock = asyncio.Lock()
    source_locks: dict[str, asyncio.Lock] = {}
    stop_event = asyncio.Event()
    interrupted = False
    last_exported_verified = 0

    loop = asyncio.get_running_loop()

    def _request_shutdown() -> None:
        nonlocal interrupted
        interrupted = True
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, _request_shutdown)

    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
    )
    task_id = progress.add_task("Processing samples", total=len(pending_jobs))

    async def _maybe_auto_export() -> None:
        nonlocal last_exported_verified
        if config.export_every <= 0 or not config.export_parquet:
            return
        async with export_lock:
            async with metrics_lock:
                verified_now = metrics.verified
            if verified_now - last_exported_verified < config.export_every:
                return
            last_exported_verified = verified_now
            records = await asyncio.to_thread(store.load_verified_records)
            if records:
                await asyncio.to_thread(
                    export_records_to_jsonl, records, output_dir / "verified_samples.jsonl"
                )
                await asyncio.to_thread(
                    export_dataset_to_parquet,
                    records,
                    output_dir,
                    test_ratio=config.test_ratio,
                )

    is_tty = sys.stdout.isatty()
    completed_count = 0
    last_log_ts = 0.0
    if not is_tty:
        print(
            f"[pipeline] Starting {len(pending_jobs)} pending jobs "
            f"(resumed={metrics.resumed_verified}, llm_workers={llm_workers}, "
            f"cpu_workers={cpu_workers}, backend={config.llm_backend}, "
            f"model={config.reconstructor_model})",
            flush=True,
        )

    async with AsyncLLMClient(config) as llm_client:
        generator = SourceGenerator(llm_client, config)
        reconstructor = CodeReconstructor(llm_client, config)

        async def _worker(job: PipelineJob, live: Live) -> None:
            nonlocal completed_count, last_log_ts
            async with job_semaphore:
                free_gb = get_free_disk_gb(output_dir)
                async with metrics_lock:
                    metrics.free_disk_gb = free_gb
                    if free_gb < config.min_free_disk_gb:
                        metrics.disk_stopped = True
                        stop_event.set()
                if stop_event.is_set():
                    progress.advance(task_id)
                    live.update(_render_dashboard(metrics, progress))
                    return

                await execute_job(
                    job,
                    generator=generator,
                    reconstructor=reconstructor,
                    ghidra_runner=ghidra_runner,
                    fuzzer_oracle=fuzzer_oracle,
                    store=store,
                    config=config,
                    metrics=metrics,
                    lock=metrics_lock,
                    source_locks=source_locks,
                    llm_semaphore=llm_semaphore,
                    cpu_semaphore=cpu_semaphore,
                )
                await _maybe_auto_export()
                progress.advance(task_id)
                live.update(_render_dashboard(metrics, progress))
                if not is_tty:
                    async with metrics_lock:
                        completed_count += 1
                        now = time.monotonic()
                        if (
                            completed_count == 1
                            or completed_count == len(pending_jobs)
                            or now - last_log_ts >= 1.5
                        ):
                            last_log_ts = now
                            attempted = metrics.verified + metrics.fail_fuzz + metrics.fail_asan
                            rate = (
                                f"{100.0 * metrics.verified / attempted:.1f}%"
                                if attempted > 0
                                else "—"
                            )
                            print(
                                f"[{completed_count}/{len(pending_jobs)}] "
                                f"verified={metrics.verified} failed={metrics.total_failed} "
                                f"(fuzz={rate}) | {job.job_key} | free={free_gb:.1f}GB",
                                flush=True,
                            )

        with Live(
            _render_dashboard(metrics, progress),
            console=console,
            refresh_per_second=4,
            disable=not is_tty,
        ) as live:
            await asyncio.gather(*(_worker(job, live) for job in pending_jobs))

    if interrupted:
        console.print(
            "[bold yellow]Graceful shutdown requested:[/bold yellow] "
            "stopped scheduling new jobs; all completed checkpoints were preserved."
        )
    if metrics.disk_stopped:
        console.print(
            f"[bold red]Stopped early by disk safety guard:[/bold red] "
            f"free space ({metrics.free_disk_gb:.2f} GB) dropped below "
            f"{config.min_free_disk_gb:.1f} GB. All completed checkpoints were preserved."
        )

    verified_records = store.load_verified_records()
    console.print(
        f"\n[bold green]Pipeline finished.[/bold green] "
        f"Total verified records in checkpoint DB: {len(verified_records)}"
    )

    if verified_records and config.export_parquet:
        export_records_to_jsonl(verified_records, output_dir / "verified_samples.jsonl")
        summary = export_dataset_to_parquet(
            verified_records,
            output_dir,
            test_ratio=config.test_ratio,
        )
        console.print(
            f"[bold cyan]Exported Parquet:[/bold cyan] "
            f"{summary.deduplicated_records} unique records "
            f"({summary.duplicates_removed} duplicates removed) -> "
            f"train={summary.train_count} ({summary.train_parquet}), "
            f"test={summary.test_count} ({summary.test_parquet})"
        )

        if config.push_to_hub:
            readme = Path(__file__).resolve().parent.parent / "dataset_card" / "README.md"
            push_dataset_to_hub(
                output_dir,
                config.push_to_hub,
                readme_path=readme,
                private=config.hub_private,
            )
            console.print(
                f"[bold green]Uploaded dataset to HF Hub:[/bold green] {config.push_to_hub}"
            )


def _parse_opt_level_arg(value: str) -> OptLevel:
    try:
        return normalize_opt_level(value)
    except ValueError as exc:
        valid = ", ".join(o.value.lstrip("-") for o in OptLevel)
        raise argparse.ArgumentTypeError(
            f"Invalid optimization level {value!r}; choose from {valid} (leading '-' optional)."
        ) from exc


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run the verified Ghidra decompilation synthetic dataset pipeline. "
            "Precedence: CLI flags > env vars > .env > --config TOML > defaults."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional TOML config file (e.g. configs/smoke.toml).",
    )
    parser.add_argument(
        "--num-samples", type=int, default=None, help="Number of jobs to plan (default: 100)."
    )
    parser.add_argument(
        "--start-index",
        type=int,
        default=None,
        help="Starting source index for sharding across multiple machines/VMs (default: 0).",
    )
    parser.add_argument(
        "--domains",
        nargs="+",
        default=None,
        choices=[d.value for d in Domain],
        help="Subset of domains to generate (default: all 12).",
    )
    parser.add_argument(
        "--langs",
        nargs="+",
        default=None,
        choices=[lang.value for lang in SourceLang],
        help="Subset of source languages to generate (default: all 4).",
    )
    parser.add_argument(
        "--archs",
        nargs="+",
        default=None,
        choices=[a.value for a in Architecture],
        help="Target architectures (default: x86_64 aarch64).",
    )
    parser.add_argument(
        "--opt-levels",
        nargs="+",
        type=_parse_opt_level_arg,
        default=None,
        metavar="OPT",
        help="Optimization levels, e.g. O2 O3 (leading '-' optional; also accepts --opt-levels=-O2).",
    )
    parser.add_argument(
        "--abi-kind",
        type=str,
        default=None,
        choices=[a.value for a in AbiKind],
        help="Default ABI contract family for target_fn (default: multi_fn_callgraph).",
    )
    parser.add_argument(
        "--abi-kinds",
        nargs="+",
        default=None,
        choices=[a.value for a in AbiKind],
        help="Mix multiple ABI families across sources (e.g. buffer multi_fn_callgraph io_vtable).",
    )
    parser.add_argument(
        "--workers", type=int, default=None, help="Default concurrency (default: 8)."
    )
    parser.add_argument(
        "--llm-workers",
        type=int,
        default=None,
        help="Max concurrent LLM/Codex CLI calls (network-bound; defaults to --workers).",
    )
    parser.add_argument(
        "--cpu-workers",
        type=int,
        default=None,
        help="Max concurrent Ghidra/Compiler/Fuzzer tasks (defaults to min(3, --workers)).",
    )
    parser.add_argument(
        "--backend",
        type=str,
        default=None,
        choices=[b.value for b in LLMBackend],
        help="LLM backend override (openai_api, openrouter, or codex_cli).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Model name override for both generator and reconstructor.",
    )
    parser.add_argument("--generator-model", type=str, default=None)
    parser.add_argument("--reconstructor-model", type=str, default=None)
    parser.add_argument(
        "--generator-effort",
        type=str,
        default=None,
        choices=["none", "low", "medium", "high", "xhigh", "max"],
        help="Reasoning effort for source generation (used by codex_cli and openrouter).",
    )
    parser.add_argument(
        "--reconstructor-effort",
        type=str,
        default=None,
        choices=["none", "low", "medium", "high", "xhigh", "max"],
        help="Reasoning effort for reconstruction (used by codex_cli and openrouter).",
    )
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Skip generation and export Parquet/JSONL from existing SQLite checkpoints.",
    )
    parser.add_argument(
        "--min-free-disk-gb",
        type=float,
        default=None,
        help="Stop scheduling new jobs if free disk drops below this threshold in GB (default: 5.0).",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=None, help="Output directory (default: output)."
    )
    parser.add_argument(
        "--test-ratio",
        type=float,
        default=None,
        help="Stratified test split ratio (default: 0.1).",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        default=None,
        help="Retry previously failed jobs.",
    )
    parser.add_argument(
        "--no-export-parquet",
        dest="export_parquet",
        action="store_false",
        default=None,
        help="Skip Parquet export at completion.",
    )
    parser.add_argument(
        "--export-parquet",
        dest="export_parquet",
        action="store_true",
        default=None,
        help="Force Parquet export at completion (overrides config/env).",
    )
    parser.add_argument(
        "--export-every",
        type=int,
        default=None,
        help="Auto-export Parquet/JSONL snapshot every N newly verified samples (default: 0, off).",
    )
    parser.add_argument(
        "--max-repair-attempts",
        type=int,
        default=None,
        help="Failure-guided self-repair retries when reconstruction fails fuzzing/ASan (0-3).",
    )
    parser.add_argument(
        "--decompiler",
        type=str,
        default=None,
        choices=[d.value for d in DecompilerBackend],
        help="Headless decompiler backend: ghidra (default), radare2, or angr.",
    )
    parser.add_argument(
        "--corpus-dir",
        type=Path,
        default=None,
        help="Optional directory of real-world C/C++/Rust/Zig files defining target_fn.",
    )
    parser.add_argument(
        "--obfuscate",
        action="store_true",
        default=None,
        help="Inject deterministic opaque predicates into C/C++ sources before compiling.",
    )
    parser.add_argument("--push-to-hub", type=str, default=None, help="Optional HF Hub repo_id.")
    parser.add_argument(
        "--hub-private",
        action="store_true",
        default=None,
        help="Create the HF Hub dataset repo as private when uploading.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run pre-flight checks (Ghidra, compilers, QEMU, disk, API key) and exit.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print resolved configuration and job plan, then exit without running.",
    )
    return parser.parse_args(argv)


def main() -> None:
    asyncio.run(run_pipeline(parse_args()))


if __name__ == "__main__":
    main()
