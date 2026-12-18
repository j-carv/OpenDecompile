"""Decoupled, read-only FastAPI server for the OpenDecompile WebUI.

Runs independently of the pipeline process and opens ``checkpoints.sqlite3`` in
strict read-only URI mode (``mode=ro`` + ``PRAGMA query_only = ON``) so a UI
crash, restart, or slow query can never interrupt or corrupt generation.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import heapq
import importlib.util
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict, deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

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

SUPPORTED_LANGS = ("c", "cpp", "rust", "zig")
SUPPORTED_ARCHS = ("x86_64", "aarch64")
SUPPORTED_OPT_LEVELS = ("-O0", "-O1", "-Os", "-O2", "-O3")
SUPPORTED_DOMAINS = (
    "binary_parser",
    "data_structures",
    "crypto",
    "math_dsp",
    "state_machine",
    "compression",
    "graph_algorithms",
    "network_protocols",
    "file_formats",
    "emulators_vms",
    "os_internals",
    "obfuscated_control_flow",
)
SUPPORTED_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
SUPPORTED_DECOMPILERS = ("ghidra", "radare2", "angr")
SUPPORTED_ABI_KINDS = ("multi_fn_callgraph", "buffer", "io_vtable")

PROVIDER_CATALOG: list[dict[str, Any]] = [
    {
        "id": "opencode_cli",
        "label": "OpenCode CLI",
        "description": "Headless opencode run (free-tier opencode/* and OpenCode Go models).",
        "default_model": "opencode/deepseek-v4.1-flash-free",
    },
    {
        "id": "opencode_zen",
        "label": "OpenCode Zen API",
        "description": "OpenAI-compatible endpoint at opencode.ai/zen/v1 (OPENCODE_API_KEY).",
        "default_model": "deepseek-v4.1-flash-free",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "description": "Unified API across frontier & open-weight models (OPENROUTER_API_KEY).",
        "default_model": "qwen/qwen3-coder",
    },
    {
        "id": "codex_cli",
        "label": "Codex CLI",
        "description": "Headless codex exec using an authenticated ChatGPT/Codex session.",
        "default_model": "gpt-6-luna",
    },
    {
        "id": "openai_api",
        "label": "OpenAI-Compatible / Ollama",
        "description": "Any OpenAI-compatible HTTP endpoint (including local Ollama).",
        "default_model": "",
    },
]

_VALID_BACKENDS = {p["id"] for p in PROVIDER_CATALOG}

_MODEL_CACHE_LOCK = threading.Lock()
_MODEL_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_MODEL_CACHE_TTL_SECONDS = 120.0


def _fetch_openai_models(url: str, *, api_key: str = "", timeout: float = 6.0) -> list[str]:
    headers = {"User-Agent": "OpenDecompile-UI", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    data = payload.get("data", []) if isinstance(payload, dict) else []
    models: list[str] = []
    seen: set[str] = set()
    for item in data:
        if isinstance(item, dict):
            mid = item.get("id")
            if isinstance(mid, str) and mid.strip() and mid not in seen:
                seen.add(mid)
                models.append(mid.strip())
    return models


def discover_provider_models(
    backend: str,
    *,
    base_url: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Fetch live available model IDs for a provider (no hardcoded lists)."""
    if backend not in _VALID_BACKENDS:
        raise HTTPException(status_code=400, detail=f"Unsupported backend: {backend}")

    clean_base = (base_url or "").strip().rstrip("/")
    cache_key = (backend, clean_base)
    now = time.monotonic()
    if not refresh:
        with _MODEL_CACHE_LOCK:
            cached = _MODEL_CACHE.get(cache_key)
            if cached is not None and (now - cached[0]) < _MODEL_CACHE_TTL_SECONDS:
                return cached[1]

    models: list[str] = []
    source = ""
    error: str | None = None

    if backend == "opencode_cli":
        oc_bin = shutil.which("opencode")
        source = "opencode models"
        if not oc_bin:
            error = "opencode CLI is not installed in this container."
        else:
            try:
                proc = subprocess.run(
                    [oc_bin, "models"],
                    capture_output=True,
                    text=True,
                    timeout=12,
                    check=False,
                )
                if proc.returncode != 0:
                    error = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                else:
                    seen: set[str] = set()
                    for line in proc.stdout.splitlines():
                        item = line.strip()
                        if item and "/" in item and " " not in item and item not in seen:
                            seen.add(item)
                            models.append(item)
            except Exception as exc:
                error = str(exc)

    elif backend == "opencode_zen":
        zen_base = clean_base or os.environ.get("GHIDRA_RE_OPENCODE_ZEN_BASE_URL", "").strip()
        if not zen_base:
            zen_base = "https://opencode.ai/zen/v1"
        url = f"{zen_base.rstrip('/')}/models"
        source = url
        api_key = os.environ.get("OPENCODE_API_KEY") or os.environ.get(
            "GHIDRA_RE_OPENCODE_API_KEY", ""
        )
        try:
            models = _fetch_openai_models(url, api_key=api_key)
        except Exception as exc:
            error = str(exc)

    elif backend == "openrouter":
        or_base = clean_base or os.environ.get("GHIDRA_RE_OPENROUTER_BASE_URL", "").strip()
        if not or_base:
            or_base = "https://openrouter.ai/api/v1"
        url = f"{or_base.rstrip('/')}/models"
        source = url
        api_key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get(
            "GHIDRA_RE_OPENROUTER_API_KEY", ""
        )
        try:
            models = _fetch_openai_models(url, api_key=api_key)
        except Exception as exc:
            error = str(exc)

    elif backend == "openai_api":
        target_base = clean_base or os.environ.get("GHIDRA_RE_LLM_BASE_URL", "").strip()
        if not target_base:
            target_base = "http://host.docker.internal:11434/v1"
        url = f"{target_base.rstrip('/')}/models"
        source = url
        api_key = os.environ.get("GHIDRA_RE_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
        try:
            models = _fetch_openai_models(url, api_key=api_key, timeout=4.0)
        except Exception as exc:
            error = f"Could not reach {url}: {exc}"

    elif backend == "codex_cli":
        cache_file = Path.home() / ".codex" / "models_cache.json"
        source = str(cache_file)
        if cache_file.is_file():
            try:
                raw = json.loads(cache_file.read_text(encoding="utf-8"))
                items = raw.get("models", []) if isinstance(raw, dict) else []
                for item in items:
                    if isinstance(item, dict):
                        slug = item.get("slug") or item.get("id")
                        if isinstance(slug, str) and slug.strip():
                            models.append(slug.strip())
            except Exception as exc:
                error = str(exc)
        if not models and not error:
            error = "Codex CLI has no live models listing endpoint; type any model ID above."

    result = {
        "backend": backend,
        "models": models,
        "source": source,
        "error": error,
    }
    if models:
        with _MODEL_CACHE_LOCK:
            _MODEL_CACHE[cache_key] = (now, result)
    return result


class _SnapshotCache:
    """Thread-safe, stat-keyed in-memory cache to avoid repeated SQLite scans over 9p/OneDrive."""

    def __init__(self, max_entries: int = 256) -> None:
        self._lock = threading.Lock()
        self._max_entries = max_entries
        self._stat_keys: dict[str, str] = {}
        self._entries: dict[tuple[Any, ...], tuple[float, Any]] = {}

    def get(self, db_key: str, stat_key: str, entry_key: tuple[Any, ...]) -> tuple[bool, Any]:
        now = time.monotonic()
        with self._lock:
            if self._stat_keys.get(db_key) != stat_key:
                self._evict_db_locked(db_key)
                self._stat_keys[db_key] = stat_key
                return False, None
            item = self._entries.get(entry_key)
            if item is None:
                return False, None
            expires_at, value = item
            if expires_at > 0 and now >= expires_at:
                self._entries.pop(entry_key, None)
                return False, None
            return True, value

    def set(
        self,
        db_key: str,
        stat_key: str,
        entry_key: tuple[Any, ...],
        value: Any,
        *,
        ttl_seconds: float = 0.0,
    ) -> None:
        expires_at = time.monotonic() + ttl_seconds if ttl_seconds > 0 else 0.0
        with self._lock:
            if self._stat_keys.get(db_key) != stat_key:
                self._evict_db_locked(db_key)
                self._stat_keys[db_key] = stat_key
            if len(self._entries) >= self._max_entries and entry_key not in self._entries:
                oldest = next(iter(self._entries))
                self._entries.pop(oldest, None)
            self._entries[entry_key] = (expires_at, value)

    def _evict_db_locked(self, db_key: str) -> None:
        stale = [k for k in self._entries if k and k[0] == db_key]
        for k in stale:
            self._entries.pop(k, None)


_CACHE = _SnapshotCache()


def _db_stat_key(db_path: Path) -> str:
    """Cheap filesystem stat signature covering DB + WAL + SHM (no SQLite scan)."""
    parts: list[str] = []
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        try:
            st = candidate.stat()
        except OSError:
            if suffix == "":
                return "missing"
            parts.append("-")
        else:
            parts.append(f"{st.st_ino}:{st.st_size}:{st.st_mtime_ns}")
    return "|".join(parts)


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
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -65536")
    with contextlib.suppress(sqlite3.Error):
        conn.execute("PRAGMA mmap_size = 268435456")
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
    return _db_stat_key(db_path)


def _format_breakdown(
    verified_counts: Counter[str], failed_counts: Counter[str]
) -> list[dict[str, Any]]:
    keys = set(verified_counts) | set(failed_counts)
    rows = [
        {
            "name": k,
            "verified": int(verified_counts.get(k, 0)),
            "failed": int(failed_counts.get(k, 0)),
        }
        for k in keys
    ]
    rows.sort(key=lambda r: (-(r["verified"] + r["failed"]), r["name"]))
    return rows


def _format_matrix(
    verified_counts: Counter[tuple[str, str]], failed_counts: Counter[tuple[str, str]]
) -> list[dict[str, Any]]:
    keys = sorted(set(verified_counts) | set(failed_counts))
    return [
        {
            "lang": lang,
            "bucket": bucket,
            "verified": int(verified_counts.get((lang, bucket), 0)),
            "failed": int(failed_counts.get((lang, bucket), 0)),
        }
        for lang, bucket in keys
    ]


def query_overview(output_dir: Path) -> dict[str, Any]:
    """Build aggregate pipeline overview metrics from checkpoints.sqlite3 in a single scan."""
    db_path = output_dir / "checkpoints.sqlite3"
    db_key = str(db_path.resolve())
    stat_key = _db_stat_key(db_path)
    cache_key = (db_key, "overview")

    if stat_key != "missing":
        hit, cached = _CACHE.get(db_key, stat_key, cache_key)
        if hit and isinstance(cached, dict):
            return {**cached, "free_disk_gb": _free_disk_gb(output_dir)}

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
        has_stage = _has_column(conn, "pipeline_runs", "current_stage")
        stage_expr = "current_stage" if has_stage else "NULL AS current_stage"

        stages: dict[str, int] = {stage: 0 for stage in FAILURE_STAGES}
        running = 0
        verified = 0
        failed = 0
        recent_done = 0
        last_updated: str | None = None
        cutoff = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()

        lang_v: Counter[str] = Counter()
        lang_f: Counter[str] = Counter()
        arch_v: Counter[str] = Counter()
        arch_f: Counter[str] = Counter()
        opt_v: Counter[str] = Counter()
        opt_f: Counter[str] = Counter()
        mat_opt_v: Counter[tuple[str, str]] = Counter()
        mat_opt_f: Counter[tuple[str, str]] = Counter()
        mat_arch_v: Counter[tuple[str, str]] = Counter()
        mat_arch_f: Counter[tuple[str, str]] = Counter()

        # Min-heaps of (updated_at, job_key, row_dict) to keep memory O(1) at any DB size
        active_heap: list[tuple[str, str, dict[str, Any]]] = []
        recent_heap: list[tuple[str, str, dict[str, Any]]] = []

        cursor = conn.execute(
            f"SELECT job_key, domain, source_lang, arch, opt_level, status, "
            f"{stage_expr}, error_stage, updated_at FROM pipeline_runs"
        )
        for row in cursor:
            job_key = str(row["job_key"])
            domain = str(row["domain"])
            lang = str(row["source_lang"])
            arch = str(row["arch"])
            opt = str(row["opt_level"])
            status = str(row["status"])
            err_stage = row["error_stage"]
            updated_at = str(row["updated_at"] or "")

            if updated_at and (last_updated is None or updated_at > last_updated):
                last_updated = updated_at

            if status == "running":
                running += 1
                item = (
                    updated_at,
                    job_key,
                    {
                        "job_key": job_key,
                        "domain": domain,
                        "source_lang": lang,
                        "arch": arch,
                        "opt_level": opt,
                        "current_stage": row["current_stage"],
                        "updated_at": updated_at,
                    },
                )
                if len(active_heap) < 24:
                    heapq.heappush(active_heap, item)
                elif item[:2] > active_heap[0][:2]:
                    heapq.heapreplace(active_heap, item)
            elif status == "verified":
                verified += 1
                lang_v[lang] += 1
                arch_v[arch] += 1
                opt_v[opt] += 1
                mat_opt_v[(lang, opt)] += 1
                mat_arch_v[(lang, arch)] += 1
            elif status == "failed":
                failed += 1
                st_name = str(err_stage or "other")
                stages[st_name] = stages.get(st_name, 0) + 1
                lang_f[lang] += 1
                arch_f[arch] += 1
                opt_f[opt] += 1
                mat_opt_f[(lang, opt)] += 1
                mat_arch_f[(lang, arch)] += 1
            else:
                continue

            if status in ("verified", "failed"):
                if updated_at >= cutoff:
                    recent_done += 1
                r_item = (
                    updated_at,
                    job_key,
                    {
                        "job_key": job_key,
                        "domain": domain,
                        "source_lang": lang,
                        "arch": arch,
                        "opt_level": opt,
                        "status": status,
                        "error_stage": err_stage,
                        "updated_at": updated_at,
                    },
                )
                if len(recent_heap) < 12:
                    heapq.heappush(recent_heap, r_item)
                elif r_item[:2] > recent_heap[0][:2]:
                    heapq.heapreplace(recent_heap, r_item)

        attempted_fuzz = verified + stages.get("fuzz", 0) + stages.get("asan", 0)
        base["running"] = running
        base["verified"] = verified
        base["failed"] = failed
        base["total"] = verified + failed
        base["fuzz_pass_rate"] = (
            round(100.0 * verified / attempted_fuzz, 1) if attempted_fuzz > 0 else None
        )
        base["stages"] = stages
        base["throughput_per_min"] = round(recent_done / 5.0, 1) if recent_done > 0 else None
        base["last_updated"] = last_updated

        if _has_table(conn, "source_cache"):
            sc = conn.execute("SELECT COUNT(*) AS cnt FROM source_cache").fetchone()
            base["cached_sources"] = int(sc["cnt"]) if sc is not None else 0

        base["by_lang"] = _format_breakdown(lang_v, lang_f)
        base["by_arch"] = _format_breakdown(arch_v, arch_f)
        base["by_opt"] = _format_breakdown(opt_v, opt_f)
        base["matrix_lang_opt"] = _format_matrix(mat_opt_v, mat_opt_f)
        base["matrix_lang_arch"] = _format_matrix(mat_arch_v, mat_arch_f)
        base["active"] = [
            entry[2] for entry in sorted(active_heap, key=lambda x: x[:2], reverse=True)
        ]
        base["recent"] = [
            entry[2] for entry in sorted(recent_heap, key=lambda x: x[:2], reverse=True)
        ]

        # Also seed the facets cache for both statuses while we already scanned the DB
        _CACHE.set(db_key, stat_key, cache_key, base, ttl_seconds=15.0)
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


def _extract_facets(
    conn: sqlite3.Connection,
    status: str,
    *,
    db_key: str,
    stat_key: str,
) -> dict[str, list[str]]:
    cache_key = (db_key, "facets", status)
    hit, cached = _CACHE.get(db_key, stat_key, cache_key)
    if hit and isinstance(cached, dict):
        return cached

    cols = ["source_lang", "arch", "opt_level", "domain"]
    if status == "failed":
        cols.append("error_stage")
    sets: dict[str, set[str]] = {col: set() for col in cols}
    col_sql = ", ".join(cols)
    for r in conn.execute(
        f"SELECT {col_sql} FROM pipeline_runs WHERE status = ?",
        (status,),
    ):
        for col in cols:
            val = r[col]
            if val is not None:
                sets[col].add(str(val))
    facets = {col: sorted(vals) for col, vals in sets.items()}
    _CACHE.set(db_key, stat_key, cache_key, facets)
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
    include_facets: bool = True,
) -> dict[str, Any]:
    """Return paginated verified samples with lightweight metadata."""
    db_path = output_dir / "checkpoints.sqlite3"
    db_key = str(db_path.resolve())
    stat_key = _db_stat_key(db_path)
    empty_facets = {"source_lang": [], "arch": [], "opt_level": [], "domain": []}
    empty: dict[str, Any] = {
        "db_exists": False,
        "total": 0,
        "limit": limit,
        "offset": offset,
        "items": [],
        "facets": empty_facets,
    }
    if stat_key == "missing":
        return empty

    page_key = (db_key, "samples", lang, arch, opt_level, domain, q, limit, offset)
    hit, cached_page = _CACHE.get(db_key, stat_key, page_key)
    if hit and isinstance(cached_page, dict):
        if include_facets and not any(cached_page["facets"].values()):
            pass
        else:
            return cached_page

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
        total_key = (db_key, "samples_total", lang, arch, opt_level, domain, q)
        t_hit, cached_total = _CACHE.get(db_key, stat_key, total_key)
        if t_hit and isinstance(cached_total, int):
            total = cached_total
        else:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM pipeline_runs WHERE {where}", params
                ).fetchone()[0]
            )
            _CACHE.set(db_key, stat_key, total_key, total)

        rows = conn.execute(
            "SELECT job_key, domain, source_lang, arch, opt_level, updated_at, "
            "json_extract(record_json, '$.compiler') AS compiler, "
            "json_extract(record_json, '$.difficulty') AS difficulty, "
            "json_extract(record_json, '$.disasm_instructions') AS disasm_instructions, "
            "json_extract(record_json, '$.branch_count') AS branch_count, "
            "json_extract(record_json, '$.fuzz_tests_passed') AS fuzz_tests_passed, "
            "json_extract(record_json, '$.asan_ubsan_clean') AS asan_ubsan_clean, "
            "json_extract(record_json, '$.num_functions') AS num_functions "
            f"FROM pipeline_runs WHERE {where} "
            "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        items = [
            {
                "job_key": r["job_key"],
                "domain": r["domain"],
                "source_lang": r["source_lang"],
                "arch": r["arch"],
                "opt_level": r["opt_level"],
                "updated_at": r["updated_at"],
                "compiler": r["compiler"],
                "difficulty": r["difficulty"],
                "disasm_instructions": r["disasm_instructions"],
                "branch_count": r["branch_count"],
                "fuzz_tests_passed": r["fuzz_tests_passed"],
                "asan_ubsan_clean": (
                    bool(r["asan_ubsan_clean"]) if r["asan_ubsan_clean"] is not None else None
                ),
                "num_functions": r["num_functions"],
            }
            for r in rows
        ]
        if include_facets:
            facets = _extract_facets(conn, "verified", db_key=db_key, stat_key=stat_key)
        else:
            f_hit, cached_facets = _CACHE.get(db_key, stat_key, (db_key, "facets", "verified"))
            facets = cached_facets if (f_hit and isinstance(cached_facets, dict)) else empty_facets

        result = {
            "db_exists": True,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": items,
            "facets": facets,
        }
        _CACHE.set(db_key, stat_key, page_key, result)
        return result
    finally:
        conn.close()


def _get_sibling_map(
    conn: sqlite3.Connection, *, db_key: str, stat_key: str
) -> dict[str, list[dict[str, Any]]]:
    cache_key = (db_key, "siblings")
    hit, cached = _CACHE.get(db_key, stat_key, cache_key)
    if hit and isinstance(cached, dict):
        return cached
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in conn.execute(
        "SELECT job_key, arch, opt_level, "
        "json_extract(record_json, '$.source_group_id') AS sgid, "
        "json_extract(record_json, '$.compiler') AS compiler, "
        "json_extract(record_json, '$.difficulty') AS difficulty "
        "FROM pipeline_runs WHERE status = 'verified' AND record_json IS NOT NULL"
    ):
        sgid = r["sgid"]
        if isinstance(sgid, str) and sgid:
            buckets[sgid].append(
                {
                    "job_key": r["job_key"],
                    "arch": r["arch"],
                    "opt_level": r["opt_level"],
                    "compiler": r["compiler"],
                    "difficulty": r["difficulty"],
                }
            )
    for entries in buckets.values():
        entries.sort(
            key=lambda e: (
                str(e.get("arch") or ""),
                str(e.get("compiler") or ""),
                str(e.get("opt_level") or ""),
            )
        )
    mapping = dict(buckets)
    _CACHE.set(db_key, stat_key, cache_key, mapping)
    return mapping


def query_sample_detail(output_dir: Path, job_key: str) -> dict[str, Any] | None:
    """Return the full verified DatasetRecord for job_key."""
    db_path = output_dir / "checkpoints.sqlite3"
    db_key = str(db_path.resolve())
    stat_key = _db_stat_key(db_path)
    if stat_key == "missing":
        return None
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
            sgid = record.get("source_group_id")
            if isinstance(sgid, str) and sgid:
                sib_map = _get_sibling_map(conn, db_key=db_key, stat_key=stat_key)
                record["siblings"] = sib_map.get(sgid, [])
            else:
                record["siblings"] = []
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
    db_key = str(db_path.resolve())
    stat_key = _db_stat_key(db_path)
    empty: dict[str, Any] = {"db_exists": False, "total_failures": 0, "groups": []}
    if stat_key == "missing":
        return empty

    cache_key = (db_key, "failures_grouped", stage, lang, arch, q)
    hit, cached = _CACHE.get(db_key, stat_key, cache_key)
    if hit and isinstance(cached, dict):
        return cached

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
        result = {
            "db_exists": True,
            "total_failures": len(rows),
            "groups": groups[:100],
        }
        _CACHE.set(db_key, stat_key, cache_key, result)
        return result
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
    include_facets: bool = True,
) -> dict[str, Any]:
    """Return paginated failed pipeline jobs with stage and error message."""
    db_path = output_dir / "checkpoints.sqlite3"
    db_key = str(db_path.resolve())
    stat_key = _db_stat_key(db_path)
    empty_facets = {
        "source_lang": [],
        "arch": [],
        "opt_level": [],
        "domain": [],
        "error_stage": [],
    }
    empty: dict[str, Any] = {
        "db_exists": False,
        "total": 0,
        "limit": limit,
        "offset": offset,
        "items": [],
        "facets": empty_facets,
    }
    if stat_key == "missing":
        return empty

    page_key = (db_key, "failures", stage, lang, arch, opt_level, domain, q, limit, offset)
    hit, cached_page = _CACHE.get(db_key, stat_key, page_key)
    if hit and isinstance(cached_page, dict):
        if include_facets and not any(cached_page["facets"].values()):
            pass
        else:
            return cached_page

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
        total_key = (db_key, "failures_total", stage, lang, arch, opt_level, domain, q)
        t_hit, cached_total = _CACHE.get(db_key, stat_key, total_key)
        if t_hit and isinstance(cached_total, int):
            total = cached_total
        else:
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM pipeline_runs WHERE {where}", params
                ).fetchone()[0]
            )
            _CACHE.set(db_key, stat_key, total_key, total)

        rows = conn.execute(
            "SELECT job_key, domain, source_lang, arch, opt_level, "
            "error_stage, error_message, updated_at "
            f"FROM pipeline_runs WHERE {where} "
            "ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        if include_facets:
            facets = _extract_facets(conn, "failed", db_key=db_key, stat_key=stat_key)
        else:
            f_hit, cached_facets = _CACHE.get(db_key, stat_key, (db_key, "facets", "failed"))
            facets = cached_facets if (f_hit and isinstance(cached_facets, dict)) else empty_facets

        result = {
            "db_exists": True,
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [dict(r) for r in rows],
            "facets": facets,
        }
        _CACHE.set(db_key, stat_key, page_key, result)
        return result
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
    llm_backend: str | None = None
    reconstructor_model: str | None = None
    reconstructor_reasoning_effort: str | None = None
    llm_base_url: str | None = None


_SECRET_ENV_KEYS = (
    "OPENROUTER_API_KEY",
    "OPENCODE_API_KEY",
    "GHIDRA_RE_LLM_API_KEY",
    "HF_TOKEN",
)


class SettingsUpdateRequest(BaseModel):
    """Runtime environment & API key updates from the WebUI Settings page."""

    openrouter_api_key: str | None = None
    opencode_api_key: str | None = None
    llm_api_key: str | None = None
    hf_token: str | None = None
    llm_base_url: str | None = None
    opencode_zen_base_url: str | None = None
    min_free_disk_gb: float | None = Field(default=None, ge=1.0, le=500.0)
    ghidra_timeout_seconds: int | None = Field(default=None, ge=10, le=1800)
    max_repair_attempts: int | None = Field(default=None, ge=0, le=3)


def _resolve_env_path() -> Path:
    explicit = os.environ.get("OPENDECOMPILE_ENV_FILE", "").strip()
    if explicit:
        return Path(explicit)
    data_dir = Path("/data")
    if data_dir.is_dir():
        return data_dir / ".env"
    return Path(".env")


def _load_persisted_env() -> None:
    env_path = _resolve_env_path()
    for key, val in _read_env_file(env_path).items():
        if key and val and key not in os.environ:
            os.environ[key] = val


def _mask_secret(value: str) -> str | None:
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) <= 6:
        return "•" * len(cleaned)
    return f"{'•' * 8}{cleaned[-4:]}"


def _read_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def _write_env_updates(env_path: Path, updates: dict[str, str | None]) -> bool:
    try:
        env_path.parent.mkdir(parents=True, exist_ok=True)
        existing_lines = (
            env_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if env_path.is_file()
            else []
        )
        seen: set[str] = set()
        new_lines: list[str] = []
        for raw_line in existing_lines:
            stripped = raw_line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                key = stripped.split("=", 1)[0].strip()
                if key in updates:
                    seen.add(key)
                    val = updates[key]
                    if val is not None and val != "":
                        new_lines.append(f"{key}={val}")
                    continue
            new_lines.append(raw_line)
        for key, val in updates.items():
            if key not in seen and val is not None and val != "":
                new_lines.append(f"{key}={val}")
        env_path.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
        return True
    except OSError:
        return False


def _collect_settings_snapshot(
    output_dir: Path,
    *,
    playground_enabled: bool,
    runner_enabled: bool,
    pipeline_available: bool,
) -> dict[str, Any]:
    env_path = _resolve_env_path()
    file_env = _read_env_file(env_path)

    def _get(name: str, default: str = "") -> str:
        return os.environ.get(name, file_env.get(name, default))

    secrets: dict[str, Any] = {}
    for key in _SECRET_ENV_KEYS:
        val = _get(key)
        secrets[key] = {"configured": bool(val.strip()), "masked": _mask_secret(val)}

    codex_auth = (Path.home() / ".codex" / "auth.json").is_file()
    opencode_auth = (Path.home() / ".local" / "share" / "opencode" / "auth.json").is_file()

    tools = {
        "ghidra": Path(_get("GHIDRA_RE_GHIDRA_INSTALL_DIR", "/opt/ghidra"))
        .joinpath("support/analyzeHeadless")
        .is_file(),
        "opencode": shutil.which("opencode") is not None,
        "codex": shutil.which("codex") is not None,
        "clang": shutil.which("clang") is not None,
        "rustc": shutil.which("rustc") is not None,
        "zig": shutil.which("zig") is not None,
    }

    return {
        "secrets": secrets,
        "defaults": {
            "llm_base_url": _get("GHIDRA_RE_LLM_BASE_URL", "http://host.docker.internal:11434/v1"),
            "opencode_zen_base_url": _get(
                "GHIDRA_RE_OPENCODE_ZEN_BASE_URL", "https://opencode.ai/zen/v1"
            ),
            "min_free_disk_gb": float(_get("GHIDRA_RE_MIN_FREE_DISK_GB", "5.0") or "5.0"),
            "ghidra_timeout_seconds": int(_get("GHIDRA_RE_GHIDRA_TIMEOUT_SECONDS", "180") or "180"),
            "max_repair_attempts": int(_get("GHIDRA_RE_MAX_REPAIR_ATTEMPTS", "0") or "0"),
        },
        "auth_files": {
            "codex_auth": codex_auth,
            "opencode_auth": opencode_auth,
        },
        "tools": tools,
        "runtime": {
            "output_dir": str(output_dir),
            "env_file_path": str(env_path),
            "env_file_exists": env_path.is_file(),
            "runner_enabled": runner_enabled and pipeline_available,
            "playground_enabled": playground_enabled and pipeline_available,
            "pipeline_available": pipeline_available,
        },
    }


class BatchConfigRequest(BaseModel):
    """Validated pipeline batch configuration for command rendering and optional execution."""

    llm_backend: str = "opencode_cli"
    generator_model: str = "opencode/deepseek-v4.1-flash-free"
    reconstructor_model: str = "opencode/deepseek-v4.1-flash-free"
    generator_reasoning_effort: str = "low"
    reconstructor_reasoning_effort: str = "medium"
    llm_base_url: str = ""
    num_samples: int = Field(default=1000, ge=1, le=500000)
    start_index: int = Field(default=0, ge=0)
    langs: list[str] = Field(default_factory=lambda: list(SUPPORTED_LANGS), min_length=1)
    archs: list[str] = Field(default_factory=lambda: list(SUPPORTED_ARCHS), min_length=1)
    opt_levels: list[str] = Field(default_factory=lambda: list(SUPPORTED_OPT_LEVELS), min_length=1)
    domains: list[str] = Field(default_factory=lambda: list(SUPPORTED_DOMAINS), min_length=1)
    abi_kind: str = "multi_fn_callgraph"
    decompiler_backend: str = "ghidra"
    llm_workers: int = Field(default=12, ge=1, le=64)
    cpu_workers: int = Field(default=3, ge=1, le=16)
    min_free_disk_gb: float = Field(default=5.0, ge=1.0, le=500.0)
    export_every: int = Field(default=250, ge=0, le=50000)
    output_dir: str = "output_v2"
    retry_failed: bool = False
    enable_obfuscation: bool = False


def _validate_batch_config(cfg: BatchConfigRequest) -> None:
    if cfg.llm_backend not in _VALID_BACKENDS:
        raise HTTPException(status_code=400, detail=f"Unsupported backend: {cfg.llm_backend}")
    if cfg.generator_reasoning_effort not in SUPPORTED_EFFORTS:
        raise HTTPException(status_code=400, detail="Invalid generator reasoning effort.")
    if cfg.reconstructor_reasoning_effort not in SUPPORTED_EFFORTS:
        raise HTTPException(status_code=400, detail="Invalid reconstructor reasoning effort.")
    if cfg.abi_kind not in SUPPORTED_ABI_KINDS:
        raise HTTPException(status_code=400, detail=f"Unsupported abi_kind: {cfg.abi_kind}")
    if cfg.decompiler_backend not in SUPPORTED_DECOMPILERS:
        raise HTTPException(status_code=400, detail="Unsupported decompiler backend.")
    if any(lang not in SUPPORTED_LANGS for lang in cfg.langs):
        raise HTTPException(status_code=400, detail="Unsupported language in langs.")
    if any(arch not in SUPPORTED_ARCHS for arch in cfg.archs):
        raise HTTPException(status_code=400, detail="Unsupported arch in archs.")
    if any(opt not in SUPPORTED_OPT_LEVELS for opt in cfg.opt_levels):
        raise HTTPException(status_code=400, detail="Unsupported opt_level in opt_levels.")
    if any(dom not in SUPPORTED_DOMAINS for dom in cfg.domains):
        raise HTTPException(status_code=400, detail="Unsupported domain in domains.")
    if not cfg.generator_model.strip() or not cfg.reconstructor_model.strip():
        raise HTTPException(status_code=400, detail="Generator and reconstructor models required.")
    if any(ch in cfg.output_dir for ch in ("..", "\n", "\r", ";", "|", "&")):
        raise HTTPException(status_code=400, detail="Invalid output_dir path.")


def _toml_str(value: str) -> str:
    return json.dumps(value)


def _toml_list(values: list[str]) -> str:
    return "[" + ", ".join(_toml_str(v) for v in values) + "]"


def _build_cli_args(
    cfg: BatchConfigRequest, *, output_dir_override: str | None = None
) -> list[str]:
    args = [
        "--backend",
        cfg.llm_backend,
        "--generator-model",
        cfg.generator_model.strip(),
        "--reconstructor-model",
        cfg.reconstructor_model.strip(),
        "--generator-effort",
        cfg.generator_reasoning_effort,
        "--reconstructor-effort",
        cfg.reconstructor_reasoning_effort,
        "--num-samples",
        str(cfg.num_samples),
        "--llm-workers",
        str(cfg.llm_workers),
        "--cpu-workers",
        str(cfg.cpu_workers),
        "--min-free-disk-gb",
        str(cfg.min_free_disk_gb),
        "--langs",
        ",".join(cfg.langs),
        "--archs",
        ",".join(cfg.archs),
        "--opt-levels",
        ",".join(o.lstrip("-") for o in cfg.opt_levels),
        "--output-dir",
        output_dir_override or cfg.output_dir.strip() or "output",
    ]
    if cfg.start_index > 0:
        args.extend(["--start-index", str(cfg.start_index)])
    if len(cfg.domains) < len(SUPPORTED_DOMAINS):
        args.extend(["--domains", ",".join(cfg.domains)])
    if cfg.export_every > 0:
        args.extend(["--export-every", str(cfg.export_every)])
    if cfg.retry_failed:
        args.append("--retry-failed")
    if cfg.enable_obfuscation:
        args.append("--enable-obfuscation")
    return args


def render_batch_config(cfg: BatchConfigRequest) -> dict[str, str]:
    """Render TOML config and ready-to-run PowerShell / CLI / Docker commands."""
    _validate_batch_config(cfg)
    toml_lines = [
        "# Generated by OpenDecompile WebUI",
        f"llm_backend = {_toml_str(cfg.llm_backend)}",
        f"generator_model = {_toml_str(cfg.generator_model.strip())}",
        f"reconstructor_model = {_toml_str(cfg.reconstructor_model.strip())}",
        f"generator_reasoning_effort = {_toml_str(cfg.generator_reasoning_effort)}",
        f"reconstructor_reasoning_effort = {_toml_str(cfg.reconstructor_reasoning_effort)}",
    ]
    if cfg.llm_base_url.strip():
        toml_lines.append(f"llm_base_url = {_toml_str(cfg.llm_base_url.strip())}")
    toml_lines.extend(
        [
            "",
            f"num_samples = {cfg.num_samples}",
            f"start_index = {cfg.start_index}",
            f"output_dir = {_toml_str(cfg.output_dir.strip() or 'output')}",
            f"langs = {_toml_list(cfg.langs)}",
            f"archs = {_toml_list(cfg.archs)}",
            f"opt_levels = {_toml_list(cfg.opt_levels)}",
            f"domains = {_toml_list(cfg.domains)}",
            f"abi_kind = {_toml_str(cfg.abi_kind)}",
            f"decompiler_backend = {_toml_str(cfg.decompiler_backend)}",
            "",
            f"llm_workers = {cfg.llm_workers}",
            f"cpu_workers = {cfg.cpu_workers}",
            f"min_free_disk_gb = {cfg.min_free_disk_gb}",
            f"export_every = {cfg.export_every}",
            f"retry_failed = {'true' if cfg.retry_failed else 'false'}",
            f"enable_obfuscation = {'true' if cfg.enable_obfuscation else 'false'}",
            "",
        ]
    )

    out_dir = cfg.output_dir.strip() or "output"
    cli_args = _build_cli_args(cfg)
    cli_cmd = "python -m scripts.run_pipeline " + " ".join(shlex.quote(a) for a in cli_args)

    ps_parts = [
        r".\scripts\run_docker.ps1",
        f"-Backend {cfg.llm_backend}",
        f"-OutputDir {out_dir}",
        f"-NumSamples {cfg.num_samples}",
        f"-LlmWorkers {cfg.llm_workers}",
        f"-CpuWorkers {cfg.cpu_workers}",
        f"-MinFreeDiskGb {cfg.min_free_disk_gb}",
        f'-GeneratorModel "{cfg.generator_model.strip()}"',
        f'-ReconstructorModel "{cfg.reconstructor_model.strip()}"',
        f"-GeneratorEffort {cfg.generator_reasoning_effort}",
        f"-ReconstructorEffort {cfg.reconstructor_reasoning_effort}",
    ]
    if cfg.llm_base_url.strip():
        ps_parts.append(f'-LlmBaseUrl "{cfg.llm_base_url.strip()}"')
    if cfg.retry_failed:
        ps_parts.append("-RetryFailed")
    ps_extra: list[str] = []
    if set(cfg.langs) != set(SUPPORTED_LANGS):
        ps_extra.extend(["--langs", ",".join(cfg.langs)])
    if set(cfg.archs) != set(SUPPORTED_ARCHS):
        ps_extra.extend(["--archs", ",".join(cfg.archs)])
    if set(cfg.opt_levels) != set(SUPPORTED_OPT_LEVELS):
        ps_extra.extend(["--opt-levels", ",".join(o.lstrip("-") for o in cfg.opt_levels)])
    if len(cfg.domains) < len(SUPPORTED_DOMAINS):
        ps_extra.extend(["--domains", ",".join(cfg.domains)])
    if cfg.start_index > 0:
        ps_extra.extend(["--start-index", str(cfg.start_index)])
    if cfg.export_every > 0:
        ps_extra.extend(["--export-every", str(cfg.export_every)])
    if cfg.enable_obfuscation:
        ps_extra.append("--enable-obfuscation")
    if ps_extra:
        ps_parts.extend(ps_extra)

    docker_args = _build_cli_args(cfg, output_dir_override="/workspace/output")
    docker_cmd = (
        f'docker run --rm --cpus 4 --memory 8g -v "${{PWD}}/{out_dir}:/workspace/output" '
        "ghidra-re-dataset python -m scripts.run_pipeline "
        + " ".join(shlex.quote(a) for a in docker_args)
    )

    return {
        "toml": "\n".join(toml_lines),
        "powershell": " ".join(ps_parts),
        "cli": cli_cmd,
        "docker": docker_cmd,
    }


class _BatchRunner:
    """Optional subprocess manager for launching scripts.run_pipeline from the UI.

    Only active when explicitly enabled (``--enable-runner`` / ``OPENDECOMPILE_ENABLE_RUNNER=1``).
    The UI server itself continues to access SQLite strictly read-only.
    """

    def __init__(self, output_dir: Path) -> None:
        self._output_dir = output_dir
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._started_at: str | None = None
        self._command: str | None = None
        self._config: dict[str, Any] | None = None
        self._logs: deque[str] = deque(maxlen=400)

    def _read_output(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            cleaned = line.rstrip("\r\n")
            if cleaned:
                with self._lock:
                    self._logs.append(cleaned)
        rc = proc.wait()
        with self._lock:
            msg = f"[runner] Process exited with code {rc}"
            if rc in (-9, 137):
                msg += " (SIGKILL / OOM — lower cpu_workers to 2-3)"
            self._logs.append(msg)

    def status(self) -> dict[str, Any] | None:
        with self._lock:
            if self._proc is None:
                return None
            rc = self._proc.poll()
            return {
                "pid": self._proc.pid,
                "running": rc is None,
                "exit_code": rc,
                "started_at": self._started_at,
                "command": self._command,
                "config": self._config,
                "log_tail": list(self._logs)[-120:],
            }

    def start(self, cfg: BatchConfigRequest) -> dict[str, Any]:
        _validate_batch_config(cfg)
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise HTTPException(status_code=409, detail="A batch is already running.")
            rendered = render_batch_config(cfg)
            cfg_path = Path(tempfile.gettempdir()) / f"opendecompile_ui_batch_{os.getpid()}.toml"
            cfg_path.write_text(rendered["toml"], encoding="utf-8")
            cmd = [
                sys.executable,
                "-u",
                "-m",
                "scripts.run_pipeline",
                "--config",
                str(cfg_path),
                "--output-dir",
                str(self._output_dir),
            ]
            env = {**os.environ, "PYTHONUNBUFFERED": "1", "NO_COLOR": "1", "TERM": "dumb"}
            self._logs.clear()
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
            )
            self._started_at = datetime.now(UTC).isoformat()
            self._command = " ".join(shlex.quote(c) for c in cmd)
            self._config = cfg.model_dump()
            self._logs.append(
                f"[runner] Started PID {self._proc.pid} | {cfg.llm_backend} · "
                f"{cfg.reconstructor_model} | num_samples={cfg.num_samples} | "
                f"llm_workers={cfg.llm_workers} cpu_workers={cfg.cpu_workers}"
            )
            threading.Thread(target=self._read_output, args=(self._proc,), daemon=True).start()
        return self.status() or {}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                return {"stopped": False, "detail": "No active batch running."}
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            return {"stopped": True, "exit_code": self._proc.poll()}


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
    enable_runner: bool | None = None,
) -> FastAPI:
    """Create the decoupled FastAPI application serving read-only API + static WebUI."""
    resolved_output = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_DIR
    resolved_dist = Path(web_dist) if web_dist is not None else DEFAULT_WEB_DIST
    _load_persisted_env()
    playground_enabled = (
        enable_playground
        if enable_playground is not None
        else os.environ.get("OPENDECOMPILE_ENABLE_PLAYGROUND", "").lower() in ("1", "true", "yes")
    )
    runner_enabled = (
        enable_runner
        if enable_runner is not None
        else os.environ.get("OPENDECOMPILE_ENABLE_RUNNER", "").lower() in ("1", "true", "yes")
    )
    pipeline_available = importlib.util.find_spec("src.config") is not None
    runner = _BatchRunner(resolved_output)

    app = FastAPI(
        title="OpenDecompile UI",
        description="Read-only live monitor and sample inspector for OpenDecompile.",
        version="0.2.0",
    )

    app.add_middleware(GZipMiddleware, minimum_size=1024)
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
        limit: int = Query(default=30, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        include_facets: bool = Query(default=True),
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
            include_facets=include_facets,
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
        limit: int = Query(default=30, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        include_facets: bool = Query(default=True),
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
            include_facets=include_facets,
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

    @app.get("/api/providers/{backend}/models")
    async def provider_models(
        backend: str,
        base_url: str | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            discover_provider_models,
            backend,
            base_url=base_url,
            refresh=refresh,
        )

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return _collect_settings_snapshot(
            resolved_output,
            playground_enabled=playground_enabled,
            runner_enabled=runner_enabled,
            pipeline_available=pipeline_available,
        )

    @app.post("/api/settings")
    def update_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
        updates: dict[str, str | None] = {}
        mapping: list[tuple[str, str | None]] = [
            ("OPENROUTER_API_KEY", req.openrouter_api_key),
            ("OPENCODE_API_KEY", req.opencode_api_key),
            ("GHIDRA_RE_LLM_API_KEY", req.llm_api_key),
            ("HF_TOKEN", req.hf_token),
            ("GHIDRA_RE_LLM_BASE_URL", req.llm_base_url),
            ("GHIDRA_RE_OPENCODE_ZEN_BASE_URL", req.opencode_zen_base_url),
        ]
        for env_key, raw_val in mapping:
            if raw_val is not None:
                cleaned = raw_val.strip()
                updates[env_key] = cleaned
                if cleaned:
                    os.environ[env_key] = cleaned
                else:
                    os.environ.pop(env_key, None)
        if req.min_free_disk_gb is not None:
            val = str(req.min_free_disk_gb)
            updates["GHIDRA_RE_MIN_FREE_DISK_GB"] = val
            os.environ["GHIDRA_RE_MIN_FREE_DISK_GB"] = val
        if req.ghidra_timeout_seconds is not None:
            val = str(req.ghidra_timeout_seconds)
            updates["GHIDRA_RE_GHIDRA_TIMEOUT_SECONDS"] = val
            os.environ["GHIDRA_RE_GHIDRA_TIMEOUT_SECONDS"] = val
        if req.max_repair_attempts is not None:
            val = str(req.max_repair_attempts)
            updates["GHIDRA_RE_MAX_REPAIR_ATTEMPTS"] = val
            os.environ["GHIDRA_RE_MAX_REPAIR_ATTEMPTS"] = val

        persisted = _write_env_updates(_resolve_env_path(), updates)
        snapshot = _collect_settings_snapshot(
            resolved_output,
            playground_enabled=playground_enabled,
            runner_enabled=runner_enabled,
            pipeline_available=pipeline_available,
        )
        snapshot["persisted_to_env"] = persisted
        return snapshot

    @app.post("/api/export")
    async def export_parquet() -> dict[str, Any]:
        if not pipeline_available:
            raise HTTPException(
                status_code=400,
                detail="Pipeline runtime is not installed in the lightweight UI image.",
            )
        db_path = resolved_output / "checkpoints.sqlite3"
        if not db_path.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"Checkpoint database not found at {db_path}.",
            )

        def _do_export() -> dict[str, Any]:
            from scripts.dataset_stats import compute_dataset_stats, update_dataset_card
            from src.exporter import (
                DatasetRecord,
                export_dataset_to_parquet,
                export_records_to_jsonl,
            )

            conn = _open_readonly(db_path)
            if conn is None:
                raise RuntimeError("Could not open checkpoints.sqlite3")
            try:
                rows = conn.execute(
                    "SELECT record_json FROM pipeline_runs "
                    "WHERE status = 'verified' AND record_json IS NOT NULL "
                    "ORDER BY updated_at ASC"
                ).fetchall()
            finally:
                conn.close()

            records = [DatasetRecord.model_validate_json(r["record_json"]) for r in rows]
            if not records:
                raise ValueError("No verified records available to export yet.")

            summary = export_dataset_to_parquet(records, resolved_output)
            jsonl_path = export_records_to_jsonl(records, resolved_output / "verified.jsonl")

            stats = compute_dataset_stats(db_path)
            updated_cards: list[str] = []
            repo_card = Path("dataset_card/README.md")
            out_card = resolved_output / "README.md"
            if repo_card.is_file():
                update_dataset_card(repo_card, stats)
                updated_cards.append(str(repo_card))
                out_card.write_text(repo_card.read_text(encoding="utf-8"), encoding="utf-8")
                updated_cards.append(str(out_card))
            else:
                update_dataset_card(out_card, stats)
                updated_cards.append(str(out_card))

            return {
                "total_input_records": summary.total_input_records,
                "deduplicated_records": summary.deduplicated_records,
                "duplicates_removed": summary.duplicates_removed,
                "train_count": summary.train_count,
                "test_count": summary.test_count,
                "train_parquet": str(summary.train_parquet),
                "test_parquet": str(summary.test_parquet),
                "jsonl_path": str(jsonl_path),
                "updated_cards": updated_cards,
            }

        try:
            return await asyncio.to_thread(_do_export)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Export failed: {exc}") from exc

    @app.get("/api/runner/status")
    def runner_status() -> dict[str, Any]:
        return {
            "enabled": runner_enabled and pipeline_available,
            "flag_enabled": runner_enabled,
            "pipeline_available": pipeline_available,
            "active_run": runner.status(),
            "providers": PROVIDER_CATALOG,
            "options": {
                "langs": list(SUPPORTED_LANGS),
                "archs": list(SUPPORTED_ARCHS),
                "opt_levels": list(SUPPORTED_OPT_LEVELS),
                "domains": list(SUPPORTED_DOMAINS),
                "efforts": list(SUPPORTED_EFFORTS),
                "decompilers": list(SUPPORTED_DECOMPILERS),
                "abi_kinds": list(SUPPORTED_ABI_KINDS),
            },
        }

    @app.post("/api/runner/render")
    def runner_render(req: BatchConfigRequest) -> dict[str, str]:
        return render_batch_config(req)

    @app.post("/api/runner/start")
    def runner_start(req: BatchConfigRequest) -> dict[str, Any]:
        if not runner_enabled:
            raise HTTPException(
                status_code=403,
                detail="Batch launcher is disabled. Start ui_server with --enable-runner or OPENDECOMPILE_ENABLE_RUNNER=1.",
            )
        if not pipeline_available:
            raise HTTPException(
                status_code=400,
                detail="Pipeline runtime is not installed in the lightweight UI image. Copy the rendered command or run the UI inside ghidra-re-dataset.",
            )
        return runner.start(req)

    @app.post("/api/runner/stop")
    def runner_stop() -> dict[str, Any]:
        if not runner_enabled:
            raise HTTPException(status_code=403, detail="Batch launcher is disabled.")
        return runner.stop()

    @app.get("/api/playground/status")
    def playground_status() -> dict[str, Any]:
        ghidra_ok = False
        default_backend = "opencode_cli"
        default_model = "opencode/deepseek-v4.1-flash-free"
        default_effort = "medium"
        try:
            from src.config import PipelineConfig

            cfg = PipelineConfig()
            ghidra_ok = cfg.analyze_headless_path.is_file() and os.access(
                cfg.analyze_headless_path, os.X_OK
            )
            default_backend = str(cfg.llm_backend)
            default_model = cfg.reconstructor_model
            default_effort = cfg.reconstructor_reasoning_effort
        except ImportError:
            pass
        return {
            "enabled": playground_enabled and pipeline_available,
            "flag_enabled": playground_enabled,
            "pipeline_available": pipeline_available,
            "ghidra_available": ghidra_ok,
            "supported_formats": [".exe", ".dll", ".so", ".o", ".elf", ".bin"],
            "default_backend": default_backend,
            "default_model": default_model,
            "default_effort": default_effort,
            "providers": PROVIDER_CATALOG,
            "efforts": list(SUPPORTED_EFFORTS),
        }

    @app.post("/api/playground/analyze/stream")
    async def playground_analyze_stream(
        file: Annotated[UploadFile, File()],
        entry_offset: Annotated[int, Form()] = 0,
        source_lang: Annotated[str, Form()] = "c",
        arch: Annotated[str, Form()] = "x86_64",
        opt_level: Annotated[str, Form()] = "-O2",
        run_llm: Annotated[bool, Form()] = False,
        llm_backend: Annotated[str | None, Form()] = None,
        reconstructor_model: Annotated[str | None, Form()] = None,
        reconstructor_reasoning_effort: Annotated[str | None, Form()] = None,
        llm_base_url: Annotated[str | None, Form()] = None,
    ) -> StreamingResponse:
        if not playground_enabled:
            raise HTTPException(
                status_code=403,
                detail="Playground is disabled. Start ui_server with --enable-playground or OPENDECOMPILE_ENABLE_PLAYGROUND=1.",
            )
        if not pipeline_available:
            raise HTTPException(
                status_code=400,
                detail="Pipeline runtime is not installed in the lightweight UI image. Run the UI inside ghidra-re-dataset to use Playground.",
            )

        max_bytes = 100 * 1024 * 1024
        safe_name = Path(file.filename or "sample.bin").name or "sample.bin"
        tmp_dir_obj = tempfile.TemporaryDirectory(prefix="od_play_")
        bin_path = Path(tmp_dir_obj.name) / safe_name

        total_bytes = 0
        header_bytes = b""
        try:
            with bin_path.open("wb") as out_f:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    if not header_bytes:
                        header_bytes = chunk[:16]
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        tmp_dir_obj.cleanup()
                        raise HTTPException(
                            status_code=413, detail="Binary exceeds 100 MB safety limit."
                        )
                    out_f.write(chunk)
        except HTTPException:
            raise
        except Exception as exc:
            tmp_dir_obj.cleanup()
            raise HTTPException(status_code=400, detail=f"Failed to read upload: {exc}") from exc
        finally:
            await file.close()

        if total_bytes == 0:
            tmp_dir_obj.cleanup()
            raise HTTPException(status_code=400, detail="Uploaded binary is empty.")

        from src.config import LLMBackend, PipelineConfig
        from src.decompiler_backends import create_decompiler
        from src.generator import strip_markdown_code_fences
        from src.ghidra_runner import GhidraError, GhidraRunner
        from src.llm_client import build_strict_json_schema, extract_json_object
        from src.reconstructor import ReconstructionResult

        overrides: dict[str, Any] = {}
        if llm_backend:
            if llm_backend not in _VALID_BACKENDS:
                tmp_dir_obj.cleanup()
                raise HTTPException(status_code=400, detail=f"Unsupported backend: {llm_backend}")
            overrides["llm_backend"] = LLMBackend(llm_backend)
        if reconstructor_model and reconstructor_model.strip():
            overrides["reconstructor_model"] = reconstructor_model.strip()
        if reconstructor_reasoning_effort:
            if reconstructor_reasoning_effort not in SUPPORTED_EFFORTS:
                tmp_dir_obj.cleanup()
                raise HTTPException(status_code=400, detail="Invalid reasoning effort.")
            overrides["reconstructor_reasoning_effort"] = reconstructor_reasoning_effort
        if llm_base_url and llm_base_url.strip():
            overrides["llm_base_url"] = llm_base_url.strip()

        cfg = PipelineConfig(**overrides)
        fmt = _detect_binary_format(header_bytes)

        def _ndjson(obj: dict[str, Any]) -> str:
            return json.dumps(obj, ensure_ascii=False) + "\n"

        async def _stream() -> AsyncIterator[str]:
            try:
                yield _ndjson(
                    {
                        "type": "stage",
                        "stage": "ghidra",
                        "message": f"Importing {safe_name} ({fmt}, {total_bytes / (1024 * 1024):.1f} MB) into Ghidra Headless...",
                    }
                )
                decompiler = create_decompiler(cfg)
                if isinstance(decompiler, GhidraRunner):
                    loop = asyncio.get_running_loop()
                    line_q: asyncio.Queue[str | None] = asyncio.Queue()

                    def _on_line(line: str) -> None:
                        cleaned = line.strip()
                        if cleaned:
                            loop.call_soon_threadsafe(line_q.put_nowait, cleaned)

                    def _run_ghidra() -> Any:
                        try:
                            return decompiler.decompile_function(
                                bin_path,
                                entry_offset,
                                max_callee_depth=1,
                                timeout_seconds=120,
                                no_analysis=True,
                                on_line=_on_line,
                            )
                        finally:
                            loop.call_soon_threadsafe(line_q.put_nowait, None)

                    task = asyncio.create_task(asyncio.to_thread(_run_ghidra))
                    while True:
                        item = await line_q.get()
                        if item is None:
                            break
                        yield _ndjson({"type": "ghidra_log", "line": item})
                    try:
                        decomp = await task
                    except (GhidraError, RuntimeError) as exc:
                        yield _ndjson({"type": "error", "detail": str(exc)})
                        return
                else:
                    try:
                        decomp = await asyncio.to_thread(
                            decompiler.decompile_function,
                            bin_path,
                            entry_offset,
                        )
                    except (GhidraError, RuntimeError) as exc:
                        yield _ndjson({"type": "error", "detail": str(exc)})
                        return
            finally:
                tmp_dir_obj.cleanup()

            result: dict[str, Any] = {
                "filename": safe_name,
                "format": fmt,
                "size_bytes": total_bytes,
                "entry_address": decomp.entry_address,
                "decompiled_c": decomp.decompiled_c,
                "disassembly": decomp.disassembly,
                "elapsed_seconds": round(decomp.elapsed_seconds, 2),
                "reasoning_trace": None,
                "reconstructed_code": None,
                "llm_backend": str(cfg.llm_backend) if run_llm else None,
                "reconstructor_model": cfg.reconstructor_model if run_llm else None,
            }
            yield _ndjson({"type": "ghidra_done", "result": result})

            if not run_llm:
                yield _ndjson({"type": "done", "result": result})
                return

            yield _ndjson(
                {
                    "type": "stage",
                    "stage": "llm",
                    "message": f"Running {cfg.llm_backend} · {cfg.reconstructor_model}...",
                }
            )

            system_prompt = (
                "You are an expert reverse engineer. Analyze the stripped Ghidra pseudo-C and "
                "disassembly of this real-world binary function, explain what it does step by step, "
                "and reconstruct clean, readable equivalent source code in the requested language. "
                "Always reply with a single valid JSON object containing `reasoning_trace` (string) "
                "and `reconstructed_code` (string)."
            )
            user_prompt = (
                f"Target language: {source_lang}\n"
                f"Architecture: {arch}\n"
                f"Optimization hint: {opt_level}\n"
                f"Binary: {safe_name} ({fmt}, entry {decomp.entry_address})\n\n"
                f"## Ghidra Pseudo-C\n```c\n{decomp.decompiled_c}\n```\n\n"
                f"## Disassembly\n```asm\n{decomp.disassembly}\n```"
            )

            thinking_chunks: list[str] = []
            text_chunks: list[str] = []

            try:
                if cfg.llm_backend == LLMBackend.OPENCODE_CLI:
                    oc_bin = shutil.which(cfg.opencode_cli_bin) or cfg.opencode_cli_bin
                    if shutil.which(oc_bin) is None and not Path(oc_bin).is_file():
                        yield _ndjson(
                            {
                                "type": "error",
                                "detail": f"OpenCode CLI '{cfg.opencode_cli_bin}' not found.",
                            }
                        )
                        return
                    schema_json = json.dumps(
                        build_strict_json_schema(ReconstructionResult), indent=2
                    )
                    combined_prompt = (
                        f"SYSTEM INSTRUCTIONS:\n{system_prompt}\n\n"
                        f"USER TASK:\n{user_prompt}\n\n"
                        f"REQUIRED JSON SCHEMA:\n```json\n{schema_json}\n```\n\n"
                        "IMPORTANT: Do NOT call any tools, run shell commands, or read/write files. "
                        "Respond ONLY with a single raw JSON object matching the required schema."
                    )
                    env = os.environ.copy()
                    api_key = cfg.opencode_api_key or os.environ.get("OPENCODE_API_KEY", "")
                    if api_key:
                        env["OPENCODE_API_KEY"] = api_key

                    proc = await asyncio.create_subprocess_exec(
                        oc_bin,
                        "run",
                        "--model",
                        cfg.reconstructor_model,
                        "--format",
                        "json",
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        env=env,
                    )
                    assert (
                        proc.stdin is not None
                        and proc.stdout is not None
                        and proc.stderr is not None
                    )
                    proc.stdin.write(combined_prompt.encode("utf-8"))
                    await proc.stdin.drain()
                    proc.stdin.close()

                    while True:
                        raw_line = await proc.stdout.readline()
                        if not raw_line:
                            break
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(ev, dict):
                            continue
                        ev_type = str(ev.get("type") or "")
                        if ev_type == "step_start":
                            yield _ndjson({"type": "llm_event", "event": "step_start"})
                        elif ev_type == "error":
                            err_obj = ev.get("error")
                            msg = (
                                err_obj.get("data", {}).get("message")
                                if isinstance(err_obj, dict)
                                and isinstance(err_obj.get("data"), dict)
                                else str(err_obj or ev)
                            )
                            yield _ndjson({"type": "error", "detail": f"OpenCode error: {msg}"})
                            proc.kill()
                            return
                        elif ev_type == "step_finish":
                            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
                            yield _ndjson(
                                {
                                    "type": "llm_tokens",
                                    "tokens": part.get("tokens"),
                                    "cost": part.get("cost"),
                                    "reason": part.get("reason"),
                                }
                            )
                        else:
                            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
                            ptype = str(part.get("type") or ev_type)
                            if ptype == "reasoning":
                                delta = str(part.get("text") or ev.get("text") or "")
                                if delta:
                                    thinking_chunks.append(delta)
                                    yield _ndjson({"type": "llm_thinking", "delta": delta})
                            elif ptype == "text":
                                delta = str(part.get("text") or ev.get("text") or "")
                                if delta:
                                    text_chunks.append(delta)
                                    yield _ndjson({"type": "llm_text", "delta": delta})

                    rc = await proc.wait()
                    if rc != 0:
                        err_b = await proc.stderr.read()
                        err_txt = err_b.decode("utf-8", errors="replace").strip()[-500:]
                        yield _ndjson(
                            {
                                "type": "error",
                                "detail": f"opencode run failed (exit {rc}): {err_txt or 'unknown error'}",
                            }
                        )
                        return

                elif cfg.llm_backend in (
                    LLMBackend.OPENAI_API,
                    LLMBackend.OPENROUTER,
                    LLMBackend.OPENCODE_ZEN,
                ):
                    import httpx

                    if cfg.llm_backend == LLMBackend.OPENROUTER:
                        base_url = cfg.openrouter_base_url.rstrip("/")
                        api_key = cfg.openrouter_api_key or os.environ.get("OPENROUTER_API_KEY", "")
                        extra_headers = {
                            "HTTP-Referer": cfg.openrouter_site_url,
                            "X-Title": cfg.openrouter_app_name,
                        }
                    elif cfg.llm_backend == LLMBackend.OPENCODE_ZEN:
                        base_url = cfg.opencode_zen_base_url.rstrip("/")
                        api_key = cfg.opencode_api_key or os.environ.get("OPENCODE_API_KEY", "")
                        extra_headers = {}
                    else:
                        base_url = cfg.llm_base_url.rstrip("/")
                        api_key = cfg.llm_api_key or os.environ.get("GHIDRA_RE_LLM_API_KEY", "")
                        extra_headers = {}

                    headers = {"Content-Type": "application/json", **extra_headers}
                    if api_key:
                        headers["Authorization"] = f"Bearer {api_key}"

                    body: dict[str, Any] = {
                        "model": cfg.reconstructor_model,
                        "temperature": 0.2,
                        "stream": True,
                        "stream_options": {"include_usage": True},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {
                                "role": "user",
                                "content": (
                                    f"{user_prompt}\n\n"
                                    "Reply with a single JSON object containing "
                                    "`reasoning_trace` (string) and `reconstructed_code` (string)."
                                ),
                            },
                        ],
                    }
                    if cfg.reconstructor_reasoning_effort != "none":
                        body["reasoning_effort"] = cfg.reconstructor_reasoning_effort

                    async with (
                        httpx.AsyncClient(timeout=cfg.llm_timeout_seconds) as client,
                        client.stream(
                            "POST", f"{base_url}/chat/completions", headers=headers, json=body
                        ) as resp,
                    ):
                        if resp.status_code >= 400:
                            err_body = (await resp.aread()).decode("utf-8", errors="replace")[:500]
                            yield _ndjson(
                                {
                                    "type": "error",
                                    "detail": f"HTTP {resp.status_code}: {err_body}",
                                }
                            )
                            return
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            if not isinstance(chunk, dict):
                                continue
                            usage = chunk.get("usage")
                            if isinstance(usage, dict):
                                yield _ndjson(
                                    {
                                        "type": "llm_tokens",
                                        "tokens": {
                                            "input": usage.get("prompt_tokens"),
                                            "output": usage.get("completion_tokens"),
                                            "total": usage.get("total_tokens"),
                                        },
                                    }
                                )
                            choices = chunk.get("choices") or []
                            if not choices or not isinstance(choices[0], dict):
                                continue
                            delta = choices[0].get("delta") or {}
                            if not isinstance(delta, dict):
                                continue
                            r_delta = delta.get("reasoning_content") or delta.get("reasoning")
                            if isinstance(r_delta, str) and r_delta:
                                thinking_chunks.append(r_delta)
                                yield _ndjson({"type": "llm_thinking", "delta": r_delta})
                            c_delta = delta.get("content")
                            if isinstance(c_delta, str) and c_delta:
                                text_chunks.append(c_delta)
                                yield _ndjson({"type": "llm_text", "delta": c_delta})

                else:
                    # Fallback for codex_cli or other backends: run non-streaming complete_json
                    from src.llm_client import AsyncLLMClient, LLMClientError

                    try:
                        async with AsyncLLMClient(cfg) as llm_client:
                            recon = await llm_client.complete_json(
                                model=cfg.reconstructor_model,
                                system_prompt=system_prompt,
                                user_prompt=user_prompt,
                                response_model=ReconstructionResult,
                                temperature=0.2,
                                reasoning_effort=cfg.reconstructor_reasoning_effort,
                            )
                        result["reasoning_trace"] = recon.reasoning_trace.strip()
                        result["reconstructed_code"] = (
                            strip_markdown_code_fences(recon.reconstructed_code) or None
                        )
                        yield _ndjson({"type": "done", "result": result})
                        return
                    except (LLMClientError, ValueError, RuntimeError) as exc:
                        yield _ndjson(
                            {"type": "error", "detail": f"LLM reconstruction failed: {exc}"}
                        )
                        return

                raw_text = "".join(text_chunks).strip()
                raw_thinking = "".join(thinking_chunks).strip()
                if not raw_text:
                    yield _ndjson({"type": "error", "detail": "LLM returned empty output."})
                    return

                try:
                    parsed = extract_json_object(raw_text)
                    trace = str(parsed.get("reasoning_trace") or raw_thinking or "").strip()
                    raw_code = str(parsed.get("reconstructed_code") or "").strip()
                    code = strip_markdown_code_fences(raw_code) if raw_code else ""
                except ValueError:
                    trace = raw_thinking
                    code = strip_markdown_code_fences(raw_text)

                result["reasoning_trace"] = trace or raw_thinking or None
                result["reconstructed_code"] = code or None
                yield _ndjson({"type": "done", "result": result})
            except Exception as exc:
                yield _ndjson(
                    {"type": "error", "detail": f"LLM stream failed: {exc or type(exc).__name__}"}
                )

        return StreamingResponse(
            _stream(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/playground/analyze")
    async def playground_analyze(req: PlaygroundRequest) -> dict[str, Any]:
        if not playground_enabled:
            raise HTTPException(
                status_code=403,
                detail="Playground is disabled. Start ui_server with --enable-playground or OPENDECOMPILE_ENABLE_PLAYGROUND=1.",
            )
        if not pipeline_available:
            raise HTTPException(
                status_code=400,
                detail="Pipeline runtime is not installed in the lightweight UI image. Run the UI inside ghidra-re-dataset to use Playground.",
            )
        try:
            raw_bytes = base64.b64decode(req.content_b64, validate=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid base64 payload: {exc}") from exc
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded binary is empty.")
        if len(raw_bytes) > 100 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Binary exceeds 100 MB safety limit.")

        from src.config import Architecture, LLMBackend, OptLevel, PipelineConfig, SourceLang
        from src.decompiler_backends import create_decompiler
        from src.ghidra_runner import GhidraError, GhidraRunner

        overrides: dict[str, Any] = {}
        if req.llm_backend:
            if req.llm_backend not in _VALID_BACKENDS:
                raise HTTPException(
                    status_code=400, detail=f"Unsupported backend: {req.llm_backend}"
                )
            overrides["llm_backend"] = LLMBackend(req.llm_backend)
        if req.reconstructor_model and req.reconstructor_model.strip():
            overrides["reconstructor_model"] = req.reconstructor_model.strip()
        if req.reconstructor_reasoning_effort:
            if req.reconstructor_reasoning_effort not in SUPPORTED_EFFORTS:
                raise HTTPException(status_code=400, detail="Invalid reasoning effort.")
            overrides["reconstructor_reasoning_effort"] = req.reconstructor_reasoning_effort
        if req.llm_base_url and req.llm_base_url.strip():
            overrides["llm_base_url"] = req.llm_base_url.strip()

        cfg = PipelineConfig(**overrides)
        fmt = _detect_binary_format(raw_bytes)
        safe_name = Path(req.filename).name or "sample.bin"

        with tempfile.TemporaryDirectory(prefix="od_play_") as tmp_str:
            bin_path = Path(tmp_str) / safe_name
            bin_path.write_bytes(raw_bytes)
            decompiler = create_decompiler(cfg)
            try:
                if isinstance(decompiler, GhidraRunner):
                    decomp = await asyncio.to_thread(
                        decompiler.decompile_function,
                        bin_path,
                        req.entry_offset,
                        max_callee_depth=1,
                        timeout_seconds=120,
                        no_analysis=True,
                    )
                else:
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
            "entry_address": decomp.entry_address,
            "decompiled_c": decomp.decompiled_c,
            "disassembly": decomp.disassembly,
            "elapsed_seconds": round(decomp.elapsed_seconds, 2),
            "reasoning_trace": None,
            "reconstructed_code": None,
            "llm_backend": str(cfg.llm_backend) if req.run_llm else None,
            "reconstructor_model": cfg.reconstructor_model if req.run_llm else None,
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
                fp = _get_fingerprint(db_path)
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
                await asyncio.sleep(2.0)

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
    parser.add_argument(
        "--enable-runner",
        action="store_true",
        help="Enable launching/stopping pipeline batches as subprocesses from the WebUI.",
    )
    args = parser.parse_args()
    uvicorn.run(
        create_app(
            output_dir=args.output_dir,
            web_dist=args.web_dist,
            enable_playground=True if args.enable_playground else None,
            enable_runner=True if args.enable_runner else None,
        ),
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()
