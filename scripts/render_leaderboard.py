"""Render a Markdown leaderboard (BENCHMARK.md) from one or more eval_model.py JSON reports."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from rich.console import Console


def _bucket_pass_rate(results: list[dict[str, Any]], key: str, value: str) -> str:
    rows = [r for r in results if r.get("status") != "skipped_compile" and r.get(key) == value]
    if not rows:
        return "—"
    passed = sum(1 for r in rows if r.get("status") == "passed")
    return f"{100.0 * passed / len(rows):.1f}%"


def render_leaderboard_markdown(reports: list[dict[str, Any]]) -> str:
    """Build a sorted Markdown leaderboard table from eval_model.py JSON payloads."""
    ordered = sorted(
        reports,
        key=lambda r: float(r.get("summary", {}).get("pass_at_1", 0.0)),
        reverse=True,
    )
    lines = [
        "# OpenDecompile-Bench Leaderboard",
        "",
        "Deterministic decompilation benchmark scored by **2,000-case ASan/UBSan differential fuzzing** (`scripts/eval_model.py`).",
        "",
        "| Rank | Model | Evaluated | pass@1 | `x86_64` | `aarch64` | `C` | `C++` | `Rust` | `Zig` | `-O0` | `-O2` | `-O3` |",
        "| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for rank, rep in enumerate(ordered, start=1):
        model = str(rep.get("model", "unknown"))
        summary = rep.get("summary", {})
        results: list[dict[str, Any]] = list(rep.get("results", []))
        evaluated = int(summary.get("evaluated", 0))
        pass_at_1 = f"**{float(summary.get('pass_at_1', 0.0)):.1f}%**"
        lines.append(
            f"| {rank} | `{model}` | {evaluated} | {pass_at_1} | "
            f"{_bucket_pass_rate(results, 'arch', 'x86_64')} | "
            f"{_bucket_pass_rate(results, 'arch', 'aarch64')} | "
            f"{_bucket_pass_rate(results, 'source_lang', 'c')} | "
            f"{_bucket_pass_rate(results, 'source_lang', 'cpp')} | "
            f"{_bucket_pass_rate(results, 'source_lang', 'rust')} | "
            f"{_bucket_pass_rate(results, 'source_lang', 'zig')} | "
            f"{_bucket_pass_rate(results, 'opt_level', '-O0')} | "
            f"{_bucket_pass_rate(results, 'opt_level', '-O2')} | "
            f"{_bucket_pass_rate(results, 'opt_level', '-O3')} |"
        )

    # Optional failure-mode summary
    fail_totals: dict[str, int] = defaultdict(int)
    for rep in ordered:
        s = rep.get("summary", {})
        for k in ("failed_reconstruct", "failed_fuzz", "failed_asan"):
            fail_totals[k] += int(s.get(k, 0))
    lines.extend(
        [
            "",
            "## Reproduce & Submit",
            "",
            "```bash",
            "python -m scripts.eval_model output/data/test-00000-of-00001.parquet \\",
            "  --backend openrouter --model <model-id> --output-json eval_results/<model>.json",
            "",
            "python -m scripts.render_leaderboard eval_results/*.json -o BENCHMARK.md",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Aggregate eval_model.py JSON reports into a Markdown leaderboard."
    )
    parser.add_argument(
        "reports",
        nargs="+",
        type=Path,
        help="One or more JSON report files produced by scripts/eval_model.py.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("BENCHMARK.md"),
        help="Output Markdown file (default: BENCHMARK.md).",
    )
    args = parser.parse_args(argv)
    payloads = [json.loads(p.read_text(encoding="utf-8")) for p in args.reports]
    md = render_leaderboard_markdown(payloads)
    args.output.write_text(md, encoding="utf-8")
    Console().print(
        f"[bold green]Wrote leaderboard ({len(payloads)} model(s)) -> {args.output}[/bold green]"
    )


if __name__ == "__main__":
    main()
