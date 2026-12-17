"""Merge multiple sharded checkpoints.sqlite3 databases into a single checkpoint DB.

Useful when sharding generation across multiple VMs/machines with ``--start-index``.
Prioritizes ``verified`` rows over ``failed`` / ``running`` rows and keeps the newest
``updated_at`` timestamp when statuses tie. Never alters the SQLite or Parquet schema.
"""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from rich.console import Console

from src.exporter import CheckpointStore, export_dataset_to_parquet, export_records_to_jsonl

_STATUS_RANK = {"verified": 3, "failed": 2, "running": 1}


@dataclass(frozen=True, slots=True)
class MergeSummary:
    """Counts produced by merging one or more source checkpoint databases."""

    sources_merged: int
    runs_inserted: int
    runs_updated: int
    runs_skipped: int
    cached_sources_merged: int


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    encoded = quote(str(db_path.resolve()), safe="/:")
    conn = sqlite3.connect(f"file:{encoded}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _rank(status: str | None) -> int:
    return _STATUS_RANK.get(status or "", 0)


def merge_checkpoint_dbs(source_paths: list[Path], target_path: Path) -> MergeSummary:
    """Merge ``source_paths`` into ``target_path`` without changing table schemas."""
    resolved_target = target_path.resolve()
    valid_sources: list[Path] = []
    for src in source_paths:
        if not src.is_file():
            raise FileNotFoundError(f"Source checkpoint DB not found: {src}")
        if src.resolve() == resolved_target:
            continue
        valid_sources.append(src)

    target_store = CheckpointStore(target_path)
    runs_inserted = 0
    runs_updated = 0
    runs_skipped = 0
    cached_sources_merged = 0

    with target_store._connect() as dst:
        for src_path in valid_sources:
            src_conn = _open_readonly(src_path)
            try:
                src_cols = {
                    str(r["name"]) for r in src_conn.execute("PRAGMA table_info(pipeline_runs)")
                }
                stage_expr = (
                    "current_stage" if "current_stage" in src_cols else "NULL AS current_stage"
                )
                for row in src_conn.execute(
                    "SELECT job_key, domain, source_lang, arch, opt_level, status, "
                    f"{stage_expr}, error_stage, error_message, record_json, updated_at "
                    "FROM pipeline_runs"
                ):
                    existing = dst.execute(
                        "SELECT status, updated_at FROM pipeline_runs WHERE job_key = ?",
                        (row["job_key"],),
                    ).fetchone()
                    if existing is None:
                        dst.execute(
                            """
                            INSERT INTO pipeline_runs (
                                job_key, domain, source_lang, arch, opt_level,
                                status, current_stage, error_stage, error_message,
                                record_json, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                row["job_key"],
                                row["domain"],
                                row["source_lang"],
                                row["arch"],
                                row["opt_level"],
                                row["status"],
                                row["current_stage"],
                                row["error_stage"],
                                row["error_message"],
                                row["record_json"],
                                row["updated_at"],
                            ),
                        )
                        runs_inserted += 1
                        continue

                    new_rank = _rank(str(row["status"]))
                    old_rank = _rank(str(existing["status"]))
                    newer = str(row["updated_at"]) > str(existing["updated_at"])
                    if new_rank > old_rank or (new_rank == old_rank and newer):
                        dst.execute(
                            """
                            UPDATE pipeline_runs SET
                                domain = ?, source_lang = ?, arch = ?, opt_level = ?,
                                status = ?, current_stage = ?, error_stage = ?,
                                error_message = ?, record_json = ?, updated_at = ?
                            WHERE job_key = ?
                            """,
                            (
                                row["domain"],
                                row["source_lang"],
                                row["arch"],
                                row["opt_level"],
                                row["status"],
                                row["current_stage"],
                                row["error_stage"],
                                row["error_message"],
                                row["record_json"],
                                row["updated_at"],
                                row["job_key"],
                            ),
                        )
                        runs_updated += 1
                    else:
                        runs_skipped += 1

                has_cache = (
                    src_conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'source_cache'"
                    ).fetchone()
                    is not None
                )
                if has_cache:
                    for row in src_conn.execute(
                        "SELECT source_group_id, domain, source_lang, source_code, created_at "
                        "FROM source_cache"
                    ):
                        cur = dst.execute(
                            """
                            INSERT OR IGNORE INTO source_cache (
                                source_group_id, domain, source_lang, source_code, created_at
                            ) VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                row["source_group_id"],
                                row["domain"],
                                row["source_lang"],
                                row["source_code"],
                                row["created_at"],
                            ),
                        )
                        if cur.rowcount:
                            cached_sources_merged += 1
            finally:
                src_conn.close()

    return MergeSummary(
        sources_merged=len(valid_sources),
        runs_inserted=runs_inserted,
        runs_updated=runs_updated,
        runs_skipped=runs_skipped,
        cached_sources_merged=cached_sources_merged,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Merge multiple sharded checkpoints.sqlite3 files into one."
    )
    parser.add_argument(
        "sources",
        nargs="+",
        type=Path,
        help="Input checkpoints.sqlite3 files to merge.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Target merged checkpoints.sqlite3 path.",
    )
    parser.add_argument(
        "--export-parquet",
        action="store_true",
        help="Also export deduplicated Parquet/JSONL splits next to --output.",
    )
    parser.add_argument(
        "--test-ratio",
        type=float,
        default=0.1,
        help="Group-aware test split ratio when --export-parquet is set (default: 0.1).",
    )
    args = parser.parse_args(argv)
    console = Console()

    summary = merge_checkpoint_dbs(args.sources, args.output)
    console.print(
        f"[bold green]Merged {summary.sources_merged} DB(s) -> {args.output}:[/bold green] "
        f"inserted={summary.runs_inserted}, updated={summary.runs_updated}, "
        f"skipped={summary.runs_skipped}, cached_sources={summary.cached_sources_merged}"
    )

    if args.export_parquet:
        store = CheckpointStore(args.output)
        records = store.load_verified_records()
        out_dir = args.output.parent
        export_records_to_jsonl(records, out_dir / "verified_samples.jsonl")
        exp = export_dataset_to_parquet(records, out_dir, test_ratio=args.test_ratio)
        console.print(
            f"[bold cyan]Exported Parquet:[/bold cyan] "
            f"{exp.deduplicated_records} unique records "
            f"(train={exp.train_count}, test={exp.test_count})"
        )


if __name__ == "__main__":
    main()
