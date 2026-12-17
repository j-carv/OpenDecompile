"""Deterministic decompilation benchmark harness evaluating any LLM on a Parquet test split.

For each test sample, compiles ``original_code`` into the ground-truth ``.so``, asks the
target LLM to reconstruct ``target_fn`` strictly from stripped ``ghidra_pseudo_c`` and
``disassembly``, and verifies bit-for-bit equivalence + ASan/UBSan safety with FuzzerOracle.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from rich.console import Console
from rich.table import Table

from src.compiler import CompilationError, compile_source_to_so
from src.config import (
    Architecture,
    CompilerToolchain,
    OptLevel,
    PipelineConfig,
    SourceLang,
    load_config,
)
from src.fuzzer_oracle import FuzzerOracle
from src.ghidra_runner import DecompilationResult
from src.llm_client import AsyncLLMClient, LLMClientError
from src.reconstructor import CodeReconstructor


@dataclass(frozen=True, slots=True)
class EvalSampleResult:
    """Outcome for a single evaluated test sample."""

    id: str
    domain: str
    source_lang: str
    arch: str
    opt_level: str
    difficulty: str
    status: str  # passed | failed_reconstruct | failed_fuzz | failed_asan | skipped_compile
    failure_reason: str | None = None


def summarize_eval_results(results: list[EvalSampleResult]) -> dict[str, Any]:
    """Compute pass@1 and breakdown metrics from per-sample evaluation outcomes."""
    evaluated = [r for r in results if r.status != "skipped_compile"]
    passed = sum(1 for r in evaluated if r.status == "passed")
    failed_recon = sum(1 for r in evaluated if r.status == "failed_reconstruct")
    failed_fuzz = sum(1 for r in evaluated if r.status == "failed_fuzz")
    failed_asan = sum(1 for r in evaluated if r.status == "failed_asan")
    skipped = len(results) - len(evaluated)
    denom = len(evaluated)
    return {
        "total_rows": len(results),
        "evaluated": denom,
        "skipped_compile": skipped,
        "passed": passed,
        "failed_reconstruct": failed_recon,
        "failed_fuzz": failed_fuzz,
        "failed_asan": failed_asan,
        "pass_at_1": round(100.0 * passed / denom, 1) if denom > 0 else 0.0,
    }


async def evaluate_split(
    parquet_path: Path,
    config: PipelineConfig,
    *,
    limit: int | None = None,
    concurrency: int = 4,
) -> list[EvalSampleResult]:
    """Evaluate the configured reconstructor model on every row in ``parquet_path``."""
    if not parquet_path.is_file():
        raise FileNotFoundError(f"Parquet split not found: {parquet_path}")
    rows: list[dict[str, Any]] = list(pq.read_table(parquet_path).to_pylist())
    if limit is not None and limit > 0:
        rows = rows[:limit]

    oracle = FuzzerOracle(config)
    sem = asyncio.Semaphore(max(1, concurrency))

    async with AsyncLLMClient(config) as llm_client:
        reconstructor = CodeReconstructor(llm_client, config)

        async def _eval_one(row: dict[str, Any]) -> EvalSampleResult:
            sample_id = str(row.get("id", ""))
            domain = str(row.get("domain", ""))
            lang = SourceLang(str(row.get("source_lang", "c")))
            arch = Architecture(str(row.get("arch", "x86_64")))
            opt = OptLevel(str(row.get("opt_level", "-O2")))
            difficulty = str(row.get("difficulty", "medium"))
            tc_raw = row.get("compiler")
            tc = CompilerToolchain(str(tc_raw)) if tc_raw else None

            async with sem:
                with tempfile.TemporaryDirectory(prefix="eval_") as tmp_str:
                    work_dir = Path(tmp_str)
                    try:
                        artifact = await asyncio.to_thread(
                            compile_source_to_so,
                            str(row["original_code"]),
                            work_dir / "orig",
                            source_lang=lang,
                            arch=arch,
                            opt_level=opt,
                            compiler_toolchain=tc,
                            config=config,
                        )
                    except (CompilationError, RuntimeError) as exc:
                        return EvalSampleResult(
                            id=sample_id,
                            domain=domain,
                            source_lang=lang.value,
                            arch=arch.value,
                            opt_level=opt.value,
                            difficulty=difficulty,
                            status="skipped_compile",
                            failure_reason=str(exc),
                        )

                    decomp = DecompilationResult(
                        decompiled_c=str(row["ghidra_pseudo_c"]),
                        disassembly=str(row["disassembly"]),
                        ghidra_signature="",
                        entry_address="0x0",
                        image_base="0x0",
                        target_offset="0x0",
                        elapsed_seconds=0.0,
                    )
                    try:
                        recon = await reconstructor.reconstruct(
                            decomp,
                            source_lang=lang,
                            arch=arch,
                            opt_level=opt,
                        )
                    except (LLMClientError, ValueError, RuntimeError) as exc:
                        return EvalSampleResult(
                            id=sample_id,
                            domain=domain,
                            source_lang=lang.value,
                            arch=arch.value,
                            opt_level=opt.value,
                            difficulty=difficulty,
                            status="failed_reconstruct",
                            failure_reason=str(exc),
                        )

                    fuzz = await asyncio.to_thread(
                        oracle.verify,
                        artifact.unstripped_so,
                        recon.reconstructed_code,
                        original_arch=arch,
                        reconstructed_lang=lang,
                    )
                    if fuzz.passed and fuzz.asan_ubsan_clean:
                        return EvalSampleResult(
                            id=sample_id,
                            domain=domain,
                            source_lang=lang.value,
                            arch=arch.value,
                            opt_level=opt.value,
                            difficulty=difficulty,
                            status="passed",
                        )
                    return EvalSampleResult(
                        id=sample_id,
                        domain=domain,
                        source_lang=lang.value,
                        arch=arch.value,
                        opt_level=opt.value,
                        difficulty=difficulty,
                        status="failed_asan" if not fuzz.asan_ubsan_clean else "failed_fuzz",
                        failure_reason=fuzz.failure_reason,
                    )

        return list(await asyncio.gather(*(_eval_one(r) for r in rows)))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Benchmark any LLM on an OpenDecompile Parquet test split."
    )
    parser.add_argument(
        "parquet",
        type=Path,
        help="Path to test Parquet file (e.g. output/data/test-00000-of-00001.parquet).",
    )
    parser.add_argument("--config", type=Path, default=None, help="Optional TOML config file.")
    parser.add_argument("--backend", type=str, default=None, help="LLM backend override.")
    parser.add_argument("--model", type=str, default=None, help="Model name to evaluate.")
    parser.add_argument("--effort", type=str, default=None, help="Reasoning effort override.")
    parser.add_argument("--limit", type=int, default=None, help="Max test samples to evaluate.")
    parser.add_argument("--concurrency", type=int, default=4, help="Parallel eval workers.")
    parser.add_argument("--output-json", type=Path, default=None, help="Optional JSON report path.")
    args = parser.parse_args(argv)

    config = load_config(
        args.config,
        cli_overrides={
            "llm_backend": args.backend,
            "reconstructor_model": args.model,
            "reconstructor_reasoning_effort": args.effort,
        },
    )
    results = asyncio.run(
        evaluate_split(args.parquet, config, limit=args.limit, concurrency=args.concurrency)
    )
    summary = summarize_eval_results(results)

    console = Console()
    table = Table(
        title=f"OpenDecompile Eval — {config.reconstructor_model}",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")
    table.add_row("Evaluated", str(summary["evaluated"]))
    table.add_row(
        "Passed (pass@1)", f"[green]{summary['passed']} ({summary['pass_at_1']}%)[/green]"
    )
    table.add_row("Failed: Reconstruct", str(summary["failed_reconstruct"]))
    table.add_row("Failed: Differential Fuzz", str(summary["failed_fuzz"]))
    table.add_row("Failed: ASan / UBSan", str(summary["failed_asan"]))
    if summary["skipped_compile"]:
        table.add_row("Skipped (orig compile)", str(summary["skipped_compile"]))
    console.print(table)

    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps(
                {
                    "model": config.reconstructor_model,
                    "backend": config.llm_backend.value,
                    "summary": summary,
                    "results": [asdict(r) for r in results],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        console.print(f"Saved JSON report -> {args.output_json}")


if __name__ == "__main__":
    main()
