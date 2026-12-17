"""Compute and display dataset quality & distribution statistics from checkpoints.sqlite3."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

from rich.console import Console
from rich.table import Table


def _percentile(sorted_vals: list[int], p: float) -> int:
    if not sorted_vals:
        return 0
    idx = min(len(sorted_vals) - 1, max(0, round((len(sorted_vals) - 1) * p)))
    return sorted_vals[idx]


def _dist_summary(values: list[int]) -> dict[str, int]:
    if not values:
        return {"min": 0, "p50": 0, "p90": 0, "max": 0}
    s = sorted(values)
    return {
        "min": s[0],
        "p50": _percentile(s, 0.5),
        "p90": _percentile(s, 0.9),
        "max": s[-1],
    }


def compute_dataset_stats(db_path: Path) -> dict[str, Any]:
    """Read verified & failed rows from checkpoints.sqlite3 in strict read-only mode."""
    if not db_path.is_file():
        raise FileNotFoundError(f"Checkpoint DB not found: {db_path}")

    encoded = quote(str(db_path.resolve()), safe="/:")
    conn = sqlite3.connect(f"file:{encoded}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    try:
        status_counts: Counter[str] = Counter()
        fail_stages: Counter[str] = Counter()
        by_lang: Counter[str] = Counter()
        by_arch: Counter[str] = Counter()
        by_compiler: Counter[str] = Counter()
        by_opt: Counter[str] = Counter()
        by_domain: Counter[str] = Counter()
        by_difficulty: Counter[str] = Counter()
        by_abi: Counter[str] = Counter()
        source_groups: set[str] = set()
        insns: list[int] = []
        branches: list[int] = []
        code_lines: list[int] = []

        for row in conn.execute(
            "SELECT status, error_stage, record_json FROM pipeline_runs"
        ):
            status = str(row["status"])
            status_counts[status] += 1
            if status == "failed" and row["error_stage"]:
                fail_stages[str(row["error_stage"])] += 1
            elif status == "verified" and row["record_json"]:
                rec = json.loads(row["record_json"])
                by_lang[str(rec.get("source_lang", "unknown"))] += 1
                by_arch[str(rec.get("arch", "unknown"))] += 1
                by_compiler[str(rec.get("compiler", "unknown"))] += 1
                by_opt[str(rec.get("opt_level", "unknown"))] += 1
                by_domain[str(rec.get("domain", "unknown"))] += 1
                by_difficulty[str(rec.get("difficulty", "unknown"))] += 1
                by_abi[str(rec.get("abi_kind", "unknown"))] += 1
                if rec.get("source_group_id"):
                    source_groups.add(str(rec["source_group_id"]))
                if isinstance(rec.get("disasm_instructions"), int):
                    insns.append(rec["disasm_instructions"])
                if isinstance(rec.get("branch_count"), int):
                    branches.append(rec["branch_count"])
                orig = rec.get("original_code")
                if isinstance(orig, str):
                    code_lines.append(len(orig.splitlines()))

        return {
            "db_path": str(db_path),
            "verified": status_counts["verified"],
            "failed": status_counts["failed"],
            "running": status_counts["running"],
            "unique_source_groups": len(source_groups),
            "fail_stages": dict(fail_stages.most_common()),
            "by_lang": dict(by_lang.most_common()),
            "by_arch": dict(by_arch.most_common()),
            "by_compiler": dict(by_compiler.most_common()),
            "by_opt": dict(by_opt.most_common()),
            "by_domain": dict(by_domain.most_common()),
            "by_difficulty": dict(by_difficulty.most_common()),
            "by_abi": dict(by_abi.most_common()),
            "disasm_instructions": _dist_summary(insns),
            "branch_count": _dist_summary(branches),
            "original_code_lines": _dist_summary(code_lines),
        }
    finally:
        conn.close()


def _print_rich_report(stats: dict[str, Any], console: Console) -> None:
    console.print(
        f"[bold cyan]OpenDecompile Dataset Stats[/bold cyan] ({stats['db_path']})\n"
        f"Verified: [green]{stats['verified']}[/green] | "
        f"Failed: [red]{stats['failed']}[/red] | "
        f"Running: {stats['running']} | "
        f"Unique source groups: {stats['unique_source_groups']}"
    )

    for title, key in (
        ("Language", "by_lang"),
        ("Architecture", "by_arch"),
        ("Compiler", "by_compiler"),
        ("Optimization", "by_opt"),
        ("Difficulty", "by_difficulty"),
        ("ABI", "by_abi"),
        ("Domain", "by_domain"),
    ):
        counts: dict[str, int] = stats[key]
        if not counts:
            continue
        table = Table(title=title, show_header=True, header_style="bold")
        table.add_column("Bucket")
        table.add_column("Verified", justify="right")
        table.add_column("Share", justify="right")
        total = max(1, sum(counts.values()))
        for name, cnt in counts.items():
            table.add_row(name, str(cnt), f"{100.0 * cnt / total:.1f}%")
        console.print(table)

    metrics = Table(title="Complexity & Length", show_header=True, header_style="bold")
    metrics.add_column("Metric")
    metrics.add_column("Min", justify="right")
    metrics.add_column("p50", justify="right")
    metrics.add_column("p90", justify="right")
    metrics.add_column("Max", justify="right")
    for label, key in (
        ("Disasm instructions", "disasm_instructions"),
        ("Branch count", "branch_count"),
        ("Original code lines", "original_code_lines"),
    ):
        d = stats[key]
        metrics.add_row(label, str(d["min"]), str(d["p50"]), str(d["p90"]), str(d["max"]))
    console.print(metrics)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Print verified dataset quality and distribution statistics."
    )
    parser.add_argument(
        "db_path",
        nargs="?",
        type=Path,
        default=Path("output/checkpoints.sqlite3"),
        help="Path to checkpoints.sqlite3 (default: output/checkpoints.sqlite3).",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output raw JSON.")
    args = parser.parse_args(argv)

    stats = compute_dataset_stats(args.db_path)
    if args.as_json:
        print(json.dumps(stats, indent=2))
    else:
        _print_rich_report(stats, Console())


if __name__ == "__main__":
    main()
