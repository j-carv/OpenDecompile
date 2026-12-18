"""Schema validation, deduplication, SQLite checkpointing, and Parquet/HF Hub export."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, Field, field_validator

_R = TypeVar("_R")
PARQUET_SCHEMA = pa.schema(
    [
        pa.field("id", pa.string(), nullable=False),
        pa.field("source_group_id", pa.string(), nullable=False),
        pa.field("domain", pa.string(), nullable=False),
        pa.field("source_lang", pa.string(), nullable=False),
        pa.field("compiler", pa.string(), nullable=False),
        pa.field("arch", pa.string(), nullable=False),
        pa.field("opt_level", pa.string(), nullable=False),
        pa.field("abi_kind", pa.string(), nullable=False),
        pa.field("num_functions", pa.int32(), nullable=False),
        pa.field("ghidra_pseudo_c", pa.string(), nullable=False),
        pa.field("disassembly", pa.string(), nullable=False),
        pa.field("reasoning_trace", pa.string(), nullable=False),
        pa.field("reconstructed_code", pa.string(), nullable=False),
        pa.field("original_code", pa.string(), nullable=False),
        pa.field("fuzz_tests_passed", pa.int32(), nullable=False),
        pa.field("asan_ubsan_clean", pa.bool_(), nullable=False),
        pa.field("disasm_instructions", pa.int32(), nullable=False),
        pa.field("branch_count", pa.int32(), nullable=False),
        pa.field("difficulty", pa.string(), nullable=False),
    ]
)

_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_WS_RE = re.compile(r"\s+")
_HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")
_GHIDRA_AUTO_NAME_RE = re.compile(
    r"\b(?:(?:FUN|LAB|DAT|local)_[0-9a-fA-F]+|(?:uVar|iVar|lVar|bVar|cVar|sVar|pVar|param_)[0-9]+)\b"
)


def compute_sample_id(
    ghidra_pseudo_c: str,
    arch: str,
    opt_level: str,
    compiler: str = "",
) -> str:
    """Compute a deterministic SHA-256 ID from Ghidra pseudo-C, arch, opt level, and compiler."""
    prefix = (
        f"{arch}\x00{opt_level}\x00{compiler}\x00" if compiler else f"{arch}\x00{opt_level}\x00"
    )
    payload = f"{prefix}{ghidra_pseudo_c.strip()}".encode()
    return hashlib.sha256(payload).hexdigest()


def compute_structural_fingerprint(code: str) -> str:
    """Normalize comments, whitespace, hex addresses, and auto-names for near-duplicate detection."""
    stripped = _COMMENT_RE.sub(" ", code)
    stripped = _GHIDRA_AUTO_NAME_RE.sub("SYM", stripped)
    stripped = _HEX_ADDR_RE.sub("HEX", stripped)
    normalized = _WS_RE.sub(" ", stripped).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class DatasetRecord(BaseModel):
    """Single verified dataset row matching the official v2 Parquet schema."""

    id: str = Field(min_length=64, max_length=64)
    source_group_id: str = Field(min_length=1)
    domain: str
    source_lang: str
    compiler: str = Field(default="clang")
    arch: str
    opt_level: str
    abi_kind: str = Field(default="buffer")
    num_functions: int = Field(default=1, ge=1)
    ghidra_pseudo_c: str = Field(min_length=1)
    disassembly: str = Field(min_length=1)
    reasoning_trace: str = Field(min_length=1)
    reconstructed_code: str = Field(min_length=1)
    original_code: str = Field(min_length=1)
    fuzz_tests_passed: int = Field(ge=1)
    asan_ubsan_clean: bool
    disasm_instructions: int = Field(ge=0)
    branch_count: int = Field(ge=0)
    difficulty: str = Field(default="medium")

    @field_validator("asan_ubsan_clean")
    @classmethod
    def _must_be_clean(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Only ASan/UBSan-clean records may be exported to the dataset.")
        return value


class ExportSummary(BaseModel):
    """Summary statistics produced by Parquet export."""

    total_input_records: int
    deduplicated_records: int
    duplicates_removed: int
    train_count: int
    test_count: int
    train_parquet: Path
    test_parquet: Path


def deduplicate_records(records: list[DatasetRecord]) -> list[DatasetRecord]:
    """Remove exact ID duplicates and structurally identical pseudo-C duplicates."""
    seen_ids: set[str] = set()
    seen_fingerprints: set[tuple[str, str, str, str]] = set()
    unique: list[DatasetRecord] = []

    for rec in records:
        if rec.id in seen_ids:
            continue
        fp = (
            rec.compiler,
            rec.arch,
            rec.opt_level,
            compute_structural_fingerprint(rec.ghidra_pseudo_c),
        )
        if fp in seen_fingerprints:
            continue
        seen_ids.add(rec.id)
        seen_fingerprints.add(fp)
        unique.append(rec)

    return unique


def stratified_train_test_split(
    records: list[DatasetRecord],
    *,
    test_ratio: float = 0.1,
) -> tuple[list[DatasetRecord], list[DatasetRecord]]:
    """Deterministically split records into train/test with zero source_group_id leakage.

    All (arch, opt_level) variants sharing a source_group_id are placed in the same split,
    stratified by (domain, source_lang).
    """
    if not 0.0 < test_ratio < 0.5:
        raise ValueError(f"test_ratio must be in (0, 0.5), got {test_ratio}")

    buckets: dict[tuple[str, str], dict[str, list[DatasetRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for rec in records:
        buckets[(rec.domain, rec.source_lang)][rec.source_group_id].append(rec)

    train: list[DatasetRecord] = []
    test: list[DatasetRecord] = []

    for key in sorted(buckets.keys()):
        group_map = buckets[key]
        group_ids = sorted(group_map.keys())
        if len(group_ids) <= 1:
            for gid in group_ids:
                train.extend(sorted(group_map[gid], key=lambda r: r.id))
            continue

        n_test_groups = max(1, round(len(group_ids) * test_ratio))
        if n_test_groups >= len(group_ids):
            n_test_groups = len(group_ids) - 1

        test_gids = group_ids[:n_test_groups]
        train_gids = group_ids[n_test_groups:]

        for gid in test_gids:
            test.extend(sorted(group_map[gid], key=lambda r: r.id))
        for gid in train_gids:
            train.extend(sorted(group_map[gid], key=lambda r: r.id))

    return train, test


def _write_parquet(records: list[DatasetRecord], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows: dict[str, list[Any]] = {field.name: [] for field in PARQUET_SCHEMA}
    for rec in records:
        dumped = rec.model_dump()
        for field in PARQUET_SCHEMA:
            rows[field.name].append(dumped[field.name])

    table = pa.Table.from_pydict(rows, schema=PARQUET_SCHEMA)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    pq.write_table(table, tmp_path, compression="zstd")
    os.replace(tmp_path, path)


def export_dataset_to_parquet(
    records: list[DatasetRecord],
    output_dir: Path,
    *,
    test_ratio: float = 0.1,
) -> ExportSummary:
    """Deduplicate, stratify into train/test splits, and write zstd-compressed Parquet files."""
    deduped = deduplicate_records(records)
    train_records, test_records = stratified_train_test_split(deduped, test_ratio=test_ratio)

    data_dir = output_dir / "data"
    train_path = data_dir / "train-00000-of-00001.parquet"
    test_path = data_dir / "test-00000-of-00001.parquet"

    _write_parquet(train_records, train_path)
    _write_parquet(test_records, test_path)

    return ExportSummary(
        total_input_records=len(records),
        deduplicated_records=len(deduped),
        duplicates_removed=len(records) - len(deduped),
        train_count=len(train_records),
        test_count=len(test_records),
        train_parquet=train_path,
        test_parquet=test_path,
    )


def export_records_to_jsonl(records: list[DatasetRecord], output_path: Path) -> Path:
    """Export verified records to a JSONL file atomically for inspection or downstream tooling."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(f"{output_path.suffix}.tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        for rec in records:
            handle.write(rec.model_dump_json() + "\n")
    os.replace(tmp_path, output_path)
    return output_path


def push_dataset_to_hub(
    output_dir: Path,
    repo_id: str,
    *,
    readme_path: Path | None = None,
    private: bool = False,
) -> None:
    """Upload exported Parquet splits and Dataset Card README.md to the Hugging Face Hub."""
    from huggingface_hub import HfApi  # imported lazily to keep offline usage fast

    api = HfApi()
    api.create_repo(repo_id=repo_id, repo_type="dataset", private=private, exist_ok=True)
    api.upload_folder(
        folder_path=str(output_dir / "data"),
        path_in_repo="data",
        repo_id=repo_id,
        repo_type="dataset",
    )
    if readme_path is not None and readme_path.is_file():
        api.upload_file(
            path_or_fileobj=str(readme_path),
            path_in_repo="README.md",
            repo_id=repo_id,
            repo_type="dataset",
        )


class CheckpointStore:
    """SQLite-backed checkpoint and telemetry store for resumable pipeline execution."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def _run_with_retry(self, fn: Callable[[sqlite3.Connection], _R], retries: int = 8) -> _R:
        """Retry transient SQLite lock/disk I/O errors (e.g. OneDrive sync or Docker 9p mounts)."""
        last_exc: sqlite3.OperationalError | None = None
        for attempt in range(retries):
            try:
                with self._connect() as conn:
                    return fn(conn)
            except sqlite3.OperationalError as exc:
                last_exc = exc
                if attempt + 1 < retries:
                    time.sleep(min(0.25 * (2**attempt), 8.0))
        assert last_exc is not None
        raise last_exc

    def _init_schema(self) -> None:
        with self._connect() as conn:
            check = conn.execute("PRAGMA quick_check").fetchone()
            if check is None or str(check[0]).lower() != "ok":
                raise sqlite3.DatabaseError(
                    f"Checkpoint DB failed integrity check ({self.db_path}): {check[0] if check else 'unknown'}"
                )
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS pipeline_runs (
                    job_key TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    arch TEXT NOT NULL,
                    opt_level TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_stage TEXT,
                    error_stage TEXT,
                    error_message TEXT,
                    record_json TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pipeline_status ON pipeline_runs(status);
                CREATE INDEX IF NOT EXISTS idx_pipeline_status_updated
                    ON pipeline_runs(status, updated_at DESC);
                CREATE TABLE IF NOT EXISTS source_cache (
                    source_group_id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    source_lang TEXT NOT NULL,
                    source_code TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(pipeline_runs)")}
            if "current_stage" not in cols:
                conn.execute("ALTER TABLE pipeline_runs ADD COLUMN current_stage TEXT")

    def get_cached_source(self, source_group_id: str) -> str | None:
        """Return cached canonical source code for source_group_id, if already generated."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT source_code FROM source_cache WHERE source_group_id = ?",
                (source_group_id,),
            ).fetchone()
            return str(row["source_code"]) if row is not None else None

    def save_cached_source(
        self,
        *,
        source_group_id: str,
        domain: str,
        source_lang: str,
        source_code: str,
    ) -> None:
        """Persist generated canonical source code for reuse across arch/opt variants."""
        now = datetime.now(UTC).isoformat()

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO source_cache (
                    source_group_id, domain, source_lang, source_code, created_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source_group_id) DO UPDATE SET
                    source_code = excluded.source_code
                """,
                (source_group_id, domain, source_lang, source_code, now),
            )

        self._run_with_retry(_op)

    def get_status(self, job_key: str) -> str | None:
        """Return the checkpoint status for job_key, or None if not yet recorded."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT status FROM pipeline_runs WHERE job_key = ?",
                (job_key,),
            ).fetchone()
            return str(row["status"]) if row is not None else None

    def record_running(
        self,
        *,
        job_key: str,
        domain: str,
        source_lang: str,
        arch: str,
        opt_level: str,
        stage: str,
    ) -> None:
        """Record an in-flight pipeline stage without ever overwriting a verified job."""
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pipeline_runs (
                    job_key, domain, source_lang, arch, opt_level,
                    status, current_stage, error_stage, error_message, record_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'running', ?, NULL, NULL, NULL, ?)
                ON CONFLICT(job_key) DO UPDATE SET
                    status = 'running',
                    current_stage = excluded.current_stage,
                    error_stage = NULL,
                    error_message = NULL,
                    record_json = NULL,
                    updated_at = excluded.updated_at
                WHERE pipeline_runs.status != 'verified'
                """,
                (job_key, domain, source_lang, arch, opt_level, stage, now),
            )

    def clear_stale_running(self) -> int:
        """Delete leftover 'running' rows from an interrupted previous run."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM pipeline_runs WHERE status = 'running'")
            return int(cur.rowcount or 0)

    def record_success(self, job_key: str, record: DatasetRecord) -> None:
        """Persist a verified DatasetRecord for job_key."""
        now = datetime.now(UTC).isoformat()
        payload = record.model_dump_json()

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO pipeline_runs (
                    job_key, domain, source_lang, arch, opt_level,
                    status, current_stage, error_stage, error_message, record_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'verified', NULL, NULL, NULL, ?, ?)
                ON CONFLICT(job_key) DO UPDATE SET
                    status = 'verified',
                    current_stage = NULL,
                    error_stage = NULL,
                    error_message = NULL,
                    record_json = excluded.record_json,
                    updated_at = excluded.updated_at
                """,
                (
                    job_key,
                    record.domain,
                    record.source_lang,
                    record.arch,
                    record.opt_level,
                    payload,
                    now,
                ),
            )

        self._run_with_retry(_op)

    def record_failure(
        self,
        *,
        job_key: str,
        domain: str,
        source_lang: str,
        arch: str,
        opt_level: str,
        stage: str,
        message: str,
    ) -> None:
        """Persist a failed pipeline attempt with its stage and diagnostic reason."""
        now = datetime.now(UTC).isoformat()

        def _op(conn: sqlite3.Connection) -> None:
            conn.execute(
                """
                INSERT INTO pipeline_runs (
                    job_key, domain, source_lang, arch, opt_level,
                    status, current_stage, error_stage, error_message, record_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'failed', NULL, ?, ?, NULL, ?)
                ON CONFLICT(job_key) DO UPDATE SET
                    status = 'failed',
                    current_stage = NULL,
                    error_stage = excluded.error_stage,
                    error_message = excluded.error_message,
                    record_json = NULL,
                    updated_at = excluded.updated_at
                """,
                (job_key, domain, source_lang, arch, opt_level, stage, message[:2000], now),
            )

        self._run_with_retry(_op)

    def load_verified_records(self) -> list[DatasetRecord]:
        """Load all verified DatasetRecord entries from the checkpoint database."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT record_json FROM pipeline_runs WHERE status = 'verified' AND record_json IS NOT NULL"
            ).fetchall()
        return [DatasetRecord.model_validate(json.loads(r["record_json"])) for r in rows]

    def summary_stats(self) -> dict[str, int]:
        """Return aggregate counts by status and failure stage."""
        stats: dict[str, int] = {"verified": 0, "failed": 0}
        with self._connect() as conn:
            for row in conn.execute(
                "SELECT status, error_stage, COUNT(*) AS cnt FROM pipeline_runs GROUP BY status, error_stage"
            ):
                status = str(row["status"])
                cnt = int(row["cnt"])
                stats[status] = stats.get(status, 0) + cnt
                if row["error_stage"]:
                    stage_key = f"fail_{row['error_stage']}"
                    stats[stage_key] = stats.get(stage_key, 0) + cnt
        return stats
