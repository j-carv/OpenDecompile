"""Decoupled, read-only FastAPI server for the OpenDecompile WebUI.

Runs independently of the pipeline process and opens ``checkpoints.sqlite3`` in
strict read-only URI mode (``mode=ro`` + ``PRAGMA query_only = ON``) so a UI
crash, restart, or slow query can never interrupt or corrupt generation.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import shutil
import sqlite3
import tempfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

DEFAULT_OUTPUT_DIR = Path(os.environ.get("GHIDRA_RE_OUTPUT_DIR", "output"))
DEFAULT_WEB_DIST = Path(
    os.environ.get(
        "OPENDECOMPILE_WEB_DIST",
        str(Path(__file__).resolve().parent.parent / "web" / "dist"),
    )
)

FAILURE_STAGES = (
    "generate",
    "compile",
    "ghidra",
    "trivial",
    "reconstruct",
    "fuzz",
    "asan",
)


def _open_readonly(db_path: Path) -> sqlite3.Connection | None:
    """Open SQLite in strict read-only mode, returning None if the DB does not exist yet."""
    if not db_path.is_file():
        return None
    encoded = quote(str(db_path.resolve()), safe="/:")
    uri = f"file:{encoded}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 3000")
    conn.execute("PRAGMA query_only = ON")
    return conn


def _free_disk_gb(path: Path) -> float | None:
    """Return free disk space in GB for path (or its nearest existing ancestor)."""
    target = path
    while not target.exists() and target != target.parent:
        target = target.parent
    if not target.exists():
        return None
    return round(shutil.disk_usage(target).free / (1024**3), 2)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    cols = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})")}
    return column in cols


def _get_fingerprint(db_path: Path) -> str:
    """Cheap snapshot fingerprint used by SSE to detect pipeline writes."""
    conn = _open_readonly(db_path)
    if conn is None:
        return "missing"
    try:
        if not _has_table(conn, "pipeline_runs"):
            return "empty"
        row = conn.execute(
            "SELECT COUNT(*) AS cnt, "
            "SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running_cnt, "
            "COALESCE(MAX(updated_at), '') AS last_ts "
            "FROM pipeline_runs"
        ).fetchone()
        return f"{row['cnt']}:{row['running_cnt'] or 0}:{row['last_ts']}"
    except sqlite3.Error:
        return "busy"
    finally:
        conn.close()


def query_overview(output_dir: Path) -> dict[str, Any]:
    """Build aggregate pipeline overview metrics from checkpoints.sqlite3."""
    db_path = output_dir / "checkpoints.sqlite3"
    base: dict[str, Any] = {
        "db_exists": False,
        "output_dir": str(output_dir),
        "free_disk_gb": _free_disk_gb(output_dir),
        "running": 0,
        "verified": 0,
        "failed": 0,
        "total": 0,
        "cached_sources": 0,
        "fuzz_pass_rate": None,
        "throughput_per_min": None,
        "last_updated": None,
        "stages": {stage: 0 for stage in FAILURE_STAGES},
        "by_lang": [],
        "by_arch": [],
        "by_opt": [],
        "matrix_lang_opt": [],
        "matrix_lang_arch": [],
        "active": [],
        "recent": [],
    }
    conn = _open_readonly(db_path)
    if conn is None:
        return base

    try:
        if not _has_table(conn, "pipeline_runs"):
            return base

        base["db_exists"] = True
        stages: dict[str, int] = {stage: 0 for stage in FAILURE_STAGES}
        running = 0
        verified = 0
        failed = 0
        for row in conn.execute(
            "SELECT status, error_stage, COUNT(*) AS cnt "
            "FROM pipeline_runs GROUP BY status, error_stage"
        ):
            cnt = int(row["cnt"])
            if row["status"] == "running":
                running += cnt
            elif row["status"] == "verified":
                verified += cnt
            elif row["status"] == "failed":
                failed += cnt
                stage = str(row["error_stage"] or "other")
                stages[stage] = stages.get(stage, 0) + cnt

        attempted_fuzz = verified + stages.get("fuzz", 0) + stages.get("asan", 0)
        base["running"] = running
        base["verified"] = verified
        base["failed"] = failed
        base["total"] = verified + failed
        base["fuzz_pass_rate"] = (
            round(100.0 * verified / attempted_fuzz, 1) if attempted_fuzz > 0 else None
        )
        base["stages"] = stages

        # Rolling 5-minute completion throughput
        cutoff = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
        tp_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM pipeline_runs "
            "WHERE status IN ('verified', 'failed') AND updated_at >= ?",
            (cutoff,),
        ).fetchone()
        recent_done = int(tp_row["cnt"]) if tp_row is not None else 0
        base["throughput_per_min"] = round(recent_done / 5.0, 1) if recent_done > 0 else None

        last_row = conn.execute("SELECT MAX(updated_at) AS ts FROM pipeline_runs").fetchone()
        base["last_updated"] = last_row["ts"] if last_row is not None else None

        if _has_table(conn, "source_cache"):
            sc = conn.execute("SELECT COUNT(*) AS cnt FROM source_cache").fetchone()
            base["cached_sources"] = int(sc["cnt"]) if sc is not None else 0

        for col, key in (
            ("source_lang", "by_lang"),
            ("arch", "by_arch"),
            ("opt_level", "by_opt"),
        ):
            rows = conn.execute(
                f"SELECT {col} AS name, "
                "SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) AS verified, "
                "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed "
                "FROM pipeline_runs WHERE status IN ('verified', 'failed') "
                f"GROUP BY {col} ORDER BY (verified + failed) DESC, {col} ASC"
            ).fetchall()
            base[key] = [
                {
                    "name": str(r["name"]),
                    "verified": int(r["verified"] or 0),
                    "failed": int(r["failed"] or 0),
                }
                for r in rows
            ]

        for col, key in (
            ("opt_level", "matrix_lang_opt"),
            ("arch", "matrix_lang_arch"),
        ):
            mrows = conn.execute(
                f"SELECT source_lang AS lang, {col} AS bucket, "
                "SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) AS verified, "
                "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed "
                "FROM pipeline_runs WHERE status IN ('verified', 'failed') "
                f"GROUP BY source_lang, {col} ORDER BY source_lang ASC, {col} ASC"
            ).fetchall()
            base[key] = [
                {
                    "lang": str(r["lang"]),
                    "bucket": str(r["bucket"]),
                    "verified": int(r["verified"] or 0),
                    "failed": int(r["failed"] or 0),
                }
                for r in mrows
            ]

        if running > 0:
            has_stage = _has_column(conn, "pipeline_runs", "current_stage")
            stage_expr = "current_stage" if has_stage else "NULL AS current_stage"
            active_rows = conn.execute(
                f"SELECT job_key, domain, source_lang, arch, opt_level, {stage_expr}, updated_at "
                "FROM pipeline_runs WHERE status = 'running' "
                "ORDER BY updated_at DESC LIMIT 24"
            ).fetchall()
            base["active"] = [dict(r) for r in active_rows]

        recent_rows = conn.execute(
            "SELECT job_key, domain, source_lang, arch, opt_level, status, "
            "error_stage, updated_at "
            "FROM pipeline_runs WHERE status IN ('verified', 'failed') "
            "ORDER BY updated_at DESC LIMIT 12"
        ).fetchall()
        base["recent"] = [dict(r) for r in recent_rows]
        return base
    finally:
        conn.close()


def _build_filters(
    *,
    status: str,
    lang: str | None = None,
    arch: str | None = None,
    opt_level: str | None = None,
    domain: str | None = None,
    stage: str | None = None,
    q: str | None = None,
) -> tuple[str, list[Any]]:
    clauses = ["status = ?"]
    params: list[Any] = [status]
    if lang:
        clauses.append("source_lang = ?")
        params.append(lang)
    if arch:
        clauses.append("arch = ?")
        params.append(arch)
    if opt_level:
        clauses.append("opt_level = ?")
        params.append(opt_level)
    if domain:
        clauses.append("domain = ?")
        params.append(domain)
    if stage:
        clauses.append("error_stage = ?")
        params.append(stage)
    if q:
        like = f"%{q.strip()}%"
        if status == "failed":
            clauses.append("(job_key LIKE ? OR domain LIKE ? OR error_message LIKE ?)")
            params.extend([like, like, like])
        else:
            clauses.append("(job_key LIKE ? OR domain LIKE ? OR source_lang LIKE ?)")
            params.extend([like, like, like])
    return " AND ".join(clauses), params


def _extract_facets(conn: sqlite3.Connection, status: str) -> dict[str, list[str]]:
    facets: dict[str, list[str]] = {}
    cols = ["source_lang", "arch", "opt_level", "domain"]
    if status == "failed":
        cols.append("error_stage")
    for col in cols:
        rows = conn.execute(
            f"SELECT DISTINCT {col} AS v FROM pipeline_runs "
            f"WHERE status = ? AND {col} IS NOT NULL ORDER BY {col} ASC",
            (status,),
        ).fetchall()
        facets[col] = [str(r["v"]) for r in rows]
    return facets


def query_samples(
    output_dir: Path,
    *,
    lang: str | None = None,
    arch: str | None = None,
    opt_level: str | None = None,
    domain: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Return paginated verified samples with lightweight metadata."""
    db_path = output_dir / "checkpoints.sqlite3"
    empty: dict[str, Any] = {
        "db_exists": False,
        "total": 0,
        "limit": limit,
        "offset": offset,
        "items": [],
        "facets": {"source_lang": [], "arch": [], "opt_level": [], "domain": []},
    }
    conn = _open_readonly(db_path)
    if conn is None:
        return empty
    try:
        if not _has_table(conn, "pipeline_runs"):
            return empty
        where, params = _build_filters(
            status="verified",
            lang=lang,
            arch=arch,
            opt_level=opt_level,
            domain=domain,
            q=q,
        )
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM pipeline_runs WHERE {where}", params).fetchone()[0]
        )
        rows = conn.execute(
            "SELECT job_key, domain, source_lang, arch, opt_level, updated_at, record_json "
            f"FROM pipeline_runs WHERE {where} "
            "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            meta: dict[str, Any] = {
                "job_key": r["job_key"],
                "domain": r["domain"],
                "source_lang": r["source_lang"],
                "arch": r["arch"],
                "opt_level": r["opt_level"],
                "updated_at": r["updated_at"],
                "compiler": None,
                "difficulty": None,
                "disasm_instructions": None,
                "branch_count": None,
                "fuzz_tests_passed": None,
                "asan_ubsan_clean": None,
                "num_functions": None,
            }
            if r["record_json"]:
                try:
                    rec = json.loads(r["record_json"])
                    for field in (
                        "compiler",
                        "difficulty",
                        "disasm_instructions",
                        "branch_count",
                        "fuzz_tests_passed",
                        "asan_ubsan_clean",
                        "num_functions",
                    ):
                        meta[field] = rec.get(field)
                except json.JSONDecodeError:
                    pass
            items.append(meta)
        return {
            "db_exists": True,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": items,
            "facets": _extract_facets(conn, "verified"),
        }
    finally:
        conn.close()


def query_sample_detail(output_dir: Path, job_key: str) -> dict[str, Any] | None:
    """Return the full verified DatasetRecord for job_key."""
    db_path = output_dir / "checkpoints.sqlite3"
    conn = _open_readonly(db_path)
    if conn is None:
        return None
    try:
        if not _has_table(conn, "pipeline_runs"):
            return None
        row = conn.execute(
            "SELECT job_key, updated_at, record_json FROM pipeline_runs "
            "WHERE job_key = ? AND status = 'verified' AND record_json IS NOT NULL",
            (job_key,),
        ).fetchone()
        if row is None:
            return None
        record = json.loads(row["record_json"])
        if isinstance(record, dict):
            record["job_key"] = row["job_key"]
            record["updated_at"] = row["updated_at"]
            siblings: list[dict[str, Any]] = []
            sgid = record.get("source_group_id")
            if isinstance(sgid, str) and sgid:
                sib_rows = conn.execute(
                    "SELECT job_key, arch, opt_level, "
                    "json_extract(record_json, '$.compiler') AS compiler, "
                    "json_extract(record_json, '$.difficulty') AS difficulty "
                    "FROM pipeline_runs "
                    "WHERE status = 'verified' AND record_json IS NOT NULL "
                    "AND json_extract(record_json, '$.source_group_id') = ? "
                    "ORDER BY arch ASC, compiler ASC, opt_level ASC",
                    (sgid,),
                ).fetchall()
                siblings = [dict(r) for r in sib_rows]
            record["siblings"] = siblings
            return record
        return None
    finally:
        conn.close()


_HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
_NUM_RE = re.compile(r"\b\d+\b")


def _normalize_error_signature(message: str | None) -> str:
    first_line = (message or "No diagnostic message").strip().splitlines()[0].strip()
    norm = _HEX_RE.sub("0x<hex>", first_line)
    norm = _NUM_RE.sub("<n>", norm)
    return norm[:160]


def query_grouped_failures(
    output_dir: Path,
    *,
    stage: str | None = None,
    lang: str | None = None,
    arch: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    """Group failed jobs by (error_stage, normalized first-line error signature)."""
    db_path = output_dir / "checkpoints.sqlite3"
    empty: dict[str, Any] = {"db_exists": False, "total_failures": 0, "groups": []}
    conn = _open_readonly(db_path)
    if conn is None:
        return empty
    try:
        if not _has_table(conn, "pipeline_runs"):
            return empty
        where, params = _build_filters(
            status="failed",
            stage=stage,
            lang=lang,
            arch=arch,
            q=q,
        )
        rows = conn.execute(
            "SELECT job_key, error_stage, error_message, updated_at "
            f"FROM pipeline_runs WHERE {where} ORDER BY updated_at DESC",
            params,
        ).fetchall()
        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            st = str(r["error_stage"] or "unknown")
            sig = _normalize_error_signature(r["error_message"])
            key = (st, sig)
            entry = buckets.get(key)
            if entry is None:
                buckets[key] = {
                    "stage": st,
                    "signature": sig,
                    "count": 1,
                    "sample_job_key": str(r["job_key"]),
                    "last_seen": str(r["updated_at"]),
                }
            else:
                entry["count"] += 1
        groups = sorted(
            buckets.values(), key=lambda g: (-int(g["count"]), g["stage"], g["signature"])
        )
        return {
            "db_exists": True,
            "total_failures": len(rows),
            "groups": groups[:100],
        }
    finally:
        conn.close()


def query_failures(
    output_dir: Path,
    *,
    stage: str | None = None,
    lang: str | None = None,
    arch: str | None = None,
    opt_level: str | None = None,
    domain: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Return paginated failed pipeline jobs with stage and error message."""
    db_path = output_dir / "checkpoints.sqlite3"
    empty: dict[str, Any] = {
        "db_exists": False,
        "total": 0,
        "limit": limit,
        "offset": offset,
        "items": [],
        "facets": {
            "source_lang": [],
            "arch": [],
            "opt_level": [],
            "domain": [],
            "error_stage": [],
        },
    }
    conn = _open_readonly(db_path)
    if conn is None:
        return empty
    try:
        if not _has_table(conn, "pipeline_runs"):
            return empty
        where, params = _build_filters(
            status="failed",
            stage=stage,
            lang=lang,
            arch=arch,
            opt_level=opt_level,
            domain=domain,
            q=q,
        )
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM pipeline_runs WHERE {where}", params).fetchone()[0]
        )
        rows = conn.execute(
            "SELECT job_key, domain, source_lang, arch, opt_level, "
            "error_stage, error_message, updated_at "
            f"FROM pipeline_runs WHERE {where} "
            "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        return {
            "db_exists": True,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [dict(r) for r in rows],
            "facets": _extract_facets(conn, "failed"),
        }
    finally:
        conn.close()


class PlaygroundRequest(BaseModel):
    """Static binary analysis request for the opt-in Bring Your Own Binary Playground."""

    filename: str
    content_b64: str
    entry_offset: int = 0
    source_lang: str = "c"
    arch: str = "x86_64"
    opt_level: str = "-O2"
    run_llm: bool = False


def _detect_binary_format(data: bytes) -> str:
    if data.startswith(b"MZ"):
        return "PE (.exe/.dll)"
    if data.startswith(b"\x7fELF"):
        return "ELF (.so/.o/bin)"
    if data[:4] in (
        b"\xfe\xed\xfa\xce",
        b"\xce\xfa\xed\xfe",
        b"\xfe\xed\xfa\xcf",
        b"\xcf\xfa\xed\xfe",
    ):
        return "Mach-O"
    return "Raw/Unknown"


def create_app(
    output_dir: Path | None = None,
    web_dist: Path | None = None,
    *,
    enable_playground: bool | None = None,
) -> FastAPI:
    """Create the decoupled FastAPI application serving read-only API + static WebUI."""
    resolved_output = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_DIR
    resolved_dist = Path(web_dist) if web_dist is not None else DEFAULT_WEB_DIST
    playground_enabled = (
        enable_playground
        if enable_playground is not None
        else os.environ.get("OPENDECOMPILE_ENABLE_PLAYGROUND", "").lower() in ("1", "true", "yes")
    )

    app = FastAPI(
        title="OpenDecompile UI",
        description="Read-only live monitor and sample inspector for OpenDecompile.",
        version="0.1.0",
    )

    # Allow local Vite dev server during development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/overview")
    def overview() -> dict[str, Any]:
        return query_overview(resolved_output)

    @app.get("/api/samples")
    def samples(
        lang: str | None = None,
        arch: str | None = None,
        opt_level: str | None = None,
        domain: str | None = None,
        q: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        return query_samples(
            resolved_output,
            lang=lang,
            arch=arch,
            opt_level=opt_level,
            domain=domain,
            q=q,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/samples/{job_key:path}")
    def sample_detail(job_key: str) -> dict[str, Any]:
        detail = query_sample_detail(resolved_output, job_key)
        if detail is None:
            raise HTTPException(status_code=404, detail=f"Sample not found: {job_key}")
        return detail

    @app.get("/api/failures")
    def failures(
        stage: str | None = None,
        lang: str | None = None,
        arch: str | None = None,
        opt_level: str | None = None,
        domain: str | None = None,
        q: str | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        return query_failures(
            resolved_output,
            stage=stage,
            lang=lang,
            arch=arch,
            opt_level=opt_level,
            domain=domain,
            q=q,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/failures/grouped")
    def failures_grouped(
        stage: str | None = None,
        lang: str | None = None,
        arch: str | None = None,
        q: str | None = None,
    ) -> dict[str, Any]:
        return query_grouped_failures(
            resolved_output,
            stage=stage,
            lang=lang,
            arch=arch,
            q=q,
        )

    @app.get("/api/playground/status")
    def playground_status() -> dict[str, Any]:
        from src.config import PipelineConfig

        cfg = PipelineConfig()
        ghidra_ok = cfg.analyze_headless_path.is_file() and os.access(
            cfg.analyze_headless_path, os.X_OK
        )
        return {
            "enabled": playground_enabled,
            "ghidra_available": ghidra_ok,
            "supported_formats": [".exe", ".dll", ".so", ".o", ".elf", ".bin"],
        }

    @app.post("/api/playground/analyze")
    async def playground_analyze(req: PlaygroundRequest) -> dict[str, Any]:
        if not playground_enabled:
            raise HTTPException(
                status_code=403,
                detail="Playground is disabled. Start ui_server with --enable-playground or OPENDECOMPILE_ENABLE_PLAYGROUND=1.",
            )
        try:
            raw_bytes = base64.b64decode(req.content_b64, validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid base64 payload: {exc}") from exc
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded binary is empty.")
        if len(raw_bytes) > 10 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Binary exceeds 10 MB safety limit.")

        from src.config import Architecture, OptLevel, PipelineConfig, SourceLang
        from src.decompiler_backends import create_decompiler
        from src.ghidra_runner import GhidraError

        cfg = PipelineConfig()
        fmt = _detect_binary_format(raw_bytes)
        safe_name = Path(req.filename).name or "sample.bin"

        with tempfile.TemporaryDirectory(prefix="od_play_") as tmp_str:
            bin_path = Path(tmp_str) / safe_name
            bin_path.write_bytes(raw_bytes)
            decompiler = create_decompiler(cfg)
            try:
                decomp = await asyncio.to_thread(
                    decompiler.decompile_function,
                    bin_path,
                    req.entry_offset,
                )
            except (GhidraError, RuntimeError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        result: dict[str, Any] = {
            "filename": safe_name,
            "format": fmt,
            "size_bytes": len(raw_bytes),
            "decompiled_c": decomp.decompiled_c,
            "disassembly": decomp.disassembly,
            "elapsed_seconds": round(decomp.elapsed_seconds, 2),
            "reasoning_trace": None,
            "reconstructed_code": None,
        }
        if req.run_llm:
            from src.llm_client import AsyncLLMClient, LLMClientError
            from src.reconstructor import CodeReconstructor

            try:
                async with AsyncLLMClient(cfg) as llm_client:
                    reconstructor = CodeReconstructor(llm_client, cfg)
                    recon = await reconstructor.reconstruct(
                        decomp,
                        source_lang=SourceLang(req.source_lang),
                        arch=Architecture(req.arch),
                        opt_level=OptLevel(req.opt_level),
                    )
                result["reasoning_trace"] = recon.reasoning_trace
                result["reconstructed_code"] = recon.reconstructed_code
            except (LLMClientError, ValueError, RuntimeError) as exc:
                raise HTTPException(
                    status_code=502, detail=f"LLM reconstruction failed: {exc}"
                ) from exc

        return result

    @app.get("/api/events")
    async def events() -> StreamingResponse:
        db_path = resolved_output / "checkpoints.sqlite3"

        async def _stream() -> AsyncIterator[str]:
            last_fp: str | None = None
            ticks_since_ping = 0
            while True:
                fp = await asyncio.to_thread(_get_fingerprint, db_path)
                if fp != last_fp:
                    last_fp = fp
                    payload = await asyncio.to_thread(query_overview, resolved_output)
                    yield f"event: overview\ndata: {json.dumps(payload)}\n\n"
                    ticks_since_ping = 0
                else:
                    ticks_since_ping += 1
                    if ticks_since_ping >= 10:
                        yield ": keep-alive\n\n"
                        ticks_since_ping = 0
                await asyncio.sleep(1.5)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    if resolved_dist.is_dir():
        assets_dir = resolved_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        index_html = resolved_dist / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str) -> FileResponse:
            candidate = (resolved_dist / full_path).resolve()
            if full_path and candidate.is_file() and resolved_dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            if not index_html.is_file():
                raise HTTPException(status_code=404, detail="WebUI bundle not built.")
            return FileResponse(index_html)

    return app


app = create_app()


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Run the read-only OpenDecompile WebUI server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000).")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory containing checkpoints.sqlite3 (default: output).",
    )
    parser.add_argument(
        "--web-dist",
        type=Path,
        default=DEFAULT_WEB_DIST,
        help="Path to the built Vite frontend bundle (default: web/dist).",
    )
    parser.add_argument(
        "--enable-playground",
        action="store_true",
        help="Enable the static Bring Your Own Binary Playground (.exe/.dll/.so/.o).",
    )
    args = parser.parse_args()
    uvicorn.run(
        create_app(
            output_dir=args.output_dir,
            web_dist=args.web_dist,
            enable_playground=True if args.enable_playground else None,
        ),
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()
