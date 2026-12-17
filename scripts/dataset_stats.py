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


STATS_START = "<!-- STATS:START -->"
STATS_END = "<!-- STATS:END -->"


def _fmt_buckets(counts: dict[str, int], total: int) -> str:
    if not counts:
        return "—"
    denom = max(1, total)
    return " · ".join(
        f"`{name}`: **{cnt:,}** ({100.0 * cnt / denom:.1f}%)" for name, cnt in counts.items()
    )


def render_card_stats_markdown(stats: dict[str, Any]) -> str:
    """Render a Hugging Face Dataset Card markdown block from computed stats."""
    verified = int(stats["verified"])
    failed = int(stats["failed"])
    groups = int(stats["unique_source_groups"])
    fail_stages: dict[str, int] = stats.get("fail_stages", {})
    attempted_fuzz = verified + fail_stages.get("fuzz", 0) + fail_stages.get("asan", 0)
    pass_rate = f"{100.0 * verified / attempted_fuzz:.1f}%" if attempted_fuzz > 0 else "—"
    insns = stats["disasm_instructions"]
    branches = stats["branch_count"]

    lines = [
        STATS_START,
        f"## Quality Metrics & Distribution (`{verified:,}` Verified Samples)",
        "",
        f"- **Verified Samples:** `{verified:,}` across **{groups:,} unique algorithm groups** (`failed`: `{failed:,}`)",
        f"- **Complexity (Disasm / Branches):** instructions `p50={insns['p50']}` (`p90={insns['p90']}`, `max={insns['max']}`) · branches `p50={branches['p50']}` (`p90={branches['p90']}`, `max={branches['max']}`)",
        f"- **Difficulty Tier:** {_fmt_buckets(stats['by_difficulty'], verified)}",
        "",
        "| Dimension | Distribution |",
        "| :--- | :--- |",
        f"| **Architectures** | {_fmt_buckets(stats['by_arch'], verified)} |",
        f"| **Optimization Levels** | {_fmt_buckets(stats['by_opt'], verified)} |",
        f"| **Languages** | {_fmt_buckets(stats['by_lang'], verified)} |",
        f"| **Compilers** | {_fmt_buckets(stats['by_compiler'], verified)} |",
        f"| **Domains** | {_fmt_buckets(stats['by_domain'], verified)} |",
        f"| **Fuzzer Pass Rate (pipeline)** | **{pass_rate}** of reconstructed candidates pass differential fuzzing + ASan/UBSan |",
        STATS_END,
    ]
    return "\n".join(lines)


def update_dataset_card(card_path: Path, stats: dict[str, Any]) -> Path:
    """Replace the STATS:START..STATS:END block in card_path (or append it if absent)."""
    block = render_card_stats_markdown(stats)
    if card_path.is_file():
        content = card_path.read_text(encoding="utf-8")
        if STATS_START in content and STATS_END in content:
            start_idx = content.index(STATS_START)
            end_idx = content.index(STATS_END) + len(STATS_END)
            updated = content[:start_idx] + block + content[end_idx:]
        else:
            updated = content.rstrip() + "\n\n" + block + "\n"
    else:
        card_path.parent.mkdir(parents=True, exist_ok=True)
        updated = block + "\n"
    card_path.write_text(updated, encoding="utf-8")
    return card_path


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
    parser.add_argument(
        "--update-card",
        nargs="?",
        const=Path("dataset_card/README.md"),
        default=None,
        type=Path,
        help="Update the stats block in dataset_card/README.md (or a custom path).",
    )
    args = parser.parse_args(argv)

    stats = compute_dataset_stats(args.db_path)
    if args.update_card is not None:
        updated_path = update_dataset_card(args.update_card, stats)
        Console().print(f"[bold green]Updated dataset card stats:[/bold green] {updated_path}")
    if args.as_json:
        print(json.dumps(stats, indent=2))
    elif args.update_card is None:
        _print_rich_report(stats, Console())


if __name__ == "__main__":
    main()
