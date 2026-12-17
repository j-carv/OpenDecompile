"""Asynchronous pipeline orchestrator with SQLite checkpointing and Rich live telemetry."""

from __future__ import annotations

import argparse
import asyncio
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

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
    LLMBackend,
    OptLevel,
    PipelineConfig,
    SourceLang,
)
from src.exporter import (
    CheckpointStore,
    DatasetRecord,
    compute_sample_id,
    export_dataset_to_parquet,
    export_records_to_jsonl,
    push_dataset_to_hub,
)
from src.fuzzer_oracle import FuzzerOracle
from src.generator import Domain, SourceGenerator
from src.ghidra_runner import GhidraError, GhidraRunner, evaluate_complexity_gate
from src.llm_client import AsyncLLMClient, LLMClientError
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
) -> list[PipelineJob]:
    """Build a balanced job plan multiplying each unique algorithm across arch x compiler x opt."""
    jobs: list[PipelineJob] = []
    source_combos = [(domain, lang) for domain in domains for lang in langs]

    source_idx = start_index
    while len(jobs) < num_samples:
        domain, lang = source_combos[source_idx % len(source_combos)]
        source_group_id = f"v2_src{source_idx:05d}_{domain.value}_{lang.value}"
        for arch in archs:
            for tc in _toolchains_for(lang, arch):
                for opt in opt_levels:
                    if len(jobs) >= num_samples:
                        break
                    job_key = (
                        f"{source_group_id}_{arch.value}_{tc.value}_{opt.value.lstrip('-')}"
                    )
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
                            abi_kind=abi_kind,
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
    ghidra_runner: GhidraRunner,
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
    # Stage 1: Canonical Source Generation (reused across all arch x opt variants)
    async with lock:
        group_lock = source_locks.setdefault(job.source_group_id, asyncio.Lock())

    async with group_lock:
        source_code = store.get_cached_source(job.source_group_id)
        if source_code is None:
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

        # Stage 2 & 3: Compile + Strip + Ghidra Headless (bounded by cpu_semaphore)
        async with cpu_semaphore:
            try:
                artifact = await asyncio.to_thread(
                    compile_source_to_so,
                    source_code,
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

        # Stage 4: Semantic Reconstruction & Reasoning Trace (bounded by llm_semaphore)
        try:
            async with llm_semaphore:
                reconstructed = await reconstructor.reconstruct(
                    decomp,
                    source_lang=job.source_lang,
                    arch=job.arch,
                    opt_level=job.opt_level,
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

        # Stage 5: Differential Fuzzing Oracle (bounded by cpu_semaphore)
        async with cpu_semaphore:
            fuzz_result = await asyncio.to_thread(
                fuzzer_oracle.verify,
                artifact.unstripped_so,
                reconstructed.reconstructed_code,
                original_arch=job.arch,
                reconstructed_lang=job.source_lang,
            )

        if not fuzz_result.passed or not fuzz_result.asan_ubsan_clean:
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


async def run_pipeline(args: argparse.Namespace) -> None:
    """Coordinate concurrent worker execution, checkpointing, and Parquet export."""
    console = Console()
    config = PipelineConfig()
    if args.backend:
        config.llm_backend = LLMBackend(args.backend)
    if args.model:
        config.generator_model = args.model
        config.reconstructor_model = args.model
    if args.generator_model:
        config.generator_model = args.generator_model
    if args.reconstructor_model:
        config.reconstructor_model = args.reconstructor_model
    if args.generator_effort:
        config.generator_reasoning_effort = args.generator_effort
    if args.reconstructor_effort:
        config.reconstructor_reasoning_effort = args.reconstructor_effort
    if args.min_free_disk_gb is not None:
        config.min_free_disk_gb = args.min_free_disk_gb

    output_dir = Path(args.output_dir)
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
                verified_records, output_dir, test_ratio=args.test_ratio
            )
            console.print(
                f"[bold green]Exported Parquet:[/bold green] "
                f"{summary.deduplicated_records} unique records "
                f"(train={summary.train_count}, test={summary.test_count})"
            )
            if args.push_to_hub:
                readme = Path(__file__).resolve().parent.parent / "dataset_card" / "README.md"
                push_dataset_to_hub(output_dir, args.push_to_hub, readme_path=readme)
                console.print(f"[bold green]Uploaded to HF Hub:[/bold green] {args.push_to_hub}")
        return

    domains = [Domain(d) for d in args.domains]
    langs = [SourceLang(lang) for lang in args.langs]
    archs = [Architecture(a) for a in args.archs]
    opt_levels = [OptLevel(o) for o in args.opt_levels]

    jobs = build_job_plan(
        num_samples=args.num_samples,
        domains=domains,
        langs=langs,
        archs=archs,
        opt_levels=opt_levels,
        start_index=args.start_index,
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
        elif status == "failed" and not args.retry_failed:
            continue
        else:
            pending_jobs.append(job)

    if args.dry_run:
        console.print(
            f"[bold cyan]Dry run:[/bold cyan] {len(jobs)} total jobs planned, "
            f"{metrics.skipped_cached} already verified, {len(pending_jobs)} pending. "
            f"Backend={config.llm_backend.value}, Model={config.generator_model}, "
            f"FreeDisk={metrics.free_disk_gb:.2f} GB (min={config.min_free_disk_gb:.1f} GB)."
        )
        return

    ghidra_runner = GhidraRunner(config)
    fuzzer_oracle = FuzzerOracle(config)
    llm_workers = args.llm_workers or args.workers
    cpu_workers = args.cpu_workers or min(3, max(1, args.workers))
    job_semaphore = asyncio.Semaphore(max(llm_workers, cpu_workers))
    llm_semaphore = asyncio.Semaphore(llm_workers)
    cpu_semaphore = asyncio.Semaphore(cpu_workers)
    metrics_lock = asyncio.Lock()
    source_locks: dict[str, asyncio.Lock] = {}
    stop_event = asyncio.Event()

    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
    )
    task_id = progress.add_task("Processing samples", total=len(pending_jobs))

    async with AsyncLLMClient(config) as llm_client:
        generator = SourceGenerator(llm_client, config)
        reconstructor = CodeReconstructor(llm_client, config)

        async def _worker(job: PipelineJob, live: Live) -> None:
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
                progress.advance(task_id)
                live.update(_render_dashboard(metrics, progress))

        with Live(_render_dashboard(metrics, progress), console=console, refresh_per_second=4) as live:
            await asyncio.gather(*(_worker(job, live) for job in pending_jobs))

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

    if verified_records and args.export_parquet:
        export_records_to_jsonl(verified_records, output_dir / "verified_samples.jsonl")
        summary = export_dataset_to_parquet(
            verified_records,
            output_dir,
            test_ratio=args.test_ratio,
        )
        console.print(
            f"[bold cyan]Exported Parquet:[/bold cyan] "
            f"{summary.deduplicated_records} unique records "
            f"({summary.duplicates_removed} duplicates removed) -> "
            f"train={summary.train_count} ({summary.train_parquet}), "
            f"test={summary.test_count} ({summary.test_parquet})"
        )

        if args.push_to_hub:
            readme = Path(__file__).resolve().parent.parent / "dataset_card" / "README.md"
            push_dataset_to_hub(output_dir, args.push_to_hub, readme_path=readme)
            console.print(f"[bold green]Uploaded dataset to HF Hub:[/bold green] {args.push_to_hub}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the verified Ghidra decompilation synthetic dataset pipeline."
    )
    parser.add_argument("--num-samples", type=int, default=100, help="Number of jobs to plan.")
    parser.add_argument(
        "--start-index",
        type=int,
        default=0,
        help="Starting source index (useful for sharding across multiple machines/VMs).",
    )
    parser.add_argument(
        "--domains",
        nargs="+",
        default=[d.value for d in Domain],
        choices=[d.value for d in Domain],
    )
    parser.add_argument(
        "--langs",
        nargs="+",
        default=[lang.value for lang in SourceLang],
        choices=[lang.value for lang in SourceLang],
    )
    parser.add_argument(
        "--archs",
        nargs="+",
        default=[Architecture.X86_64.value, Architecture.AARCH64.value],
        choices=[a.value for a in Architecture],
    )
    parser.add_argument(
        "--opt-levels",
        nargs="+",
        default=[o.value for o in OptLevel],
        choices=[o.value for o in OptLevel],
    )
    parser.add_argument("--workers", type=int, default=8, help="Default concurrency.")
    parser.add_argument(
        "--llm-workers",
        type=int,
        default=None,
        help="Max concurrent LLM/Codex CLI calls (network-bound; e.g. 8-12).",
    )
    parser.add_argument(
        "--cpu-workers",
        type=int,
        default=None,
        help="Max concurrent Ghidra/Compiler/Fuzzer tasks (CPU/RAM-bound; e.g. 2-3).",
    )
    parser.add_argument(
        "--backend",
        type=str,
        default=None,
        choices=[b.value for b in LLMBackend],
        help="LLM backend override (openai_api or codex_cli).",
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
    )
    parser.add_argument(
        "--reconstructor-effort",
        type=str,
        default=None,
        choices=["none", "low", "medium", "high", "xhigh", "max"],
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
        help="Stop scheduling new jobs if free disk drops below this threshold in GB.",
    )
    parser.add_argument("--output-dir", type=str, default="output", help="Output directory.")
    parser.add_argument("--test-ratio", type=float, default=0.1, help="Stratified test split ratio.")
    parser.add_argument("--retry-failed", action="store_true", help="Retry previously failed jobs.")
    parser.add_argument(
        "--no-export-parquet",
        dest="export_parquet",
        action="store_false",
        default=True,
        help="Skip Parquet export at completion.",
    )
    parser.add_argument("--push-to-hub", type=str, default=None, help="Optional HF Hub repo_id.")
    parser.add_argument("--dry-run", action="store_true", help="Plan jobs and exit without running.")
    return parser.parse_args()


def main() -> None:
    asyncio.run(run_pipeline(parse_args()))


if __name__ == "__main__":
    main()
