"""Unit tests for LLM parsing, deduplication, SQLite checkpoints, Parquet export, and orchestration."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest
from pydantic import BaseModel

from scripts.run_pipeline import (
    build_config_from_args,
    build_job_plan,
    get_free_disk_gb,
    parse_args,
    run_pipeline,
)
from src.config import (
    AbiKind,
    Architecture,
    LLMBackend,
    OptLevel,
    PipelineConfig,
    SourceLang,
    load_config,
    normalize_opt_level,
)
from src.exporter import (
    PARQUET_SCHEMA,
    CheckpointStore,
    DatasetRecord,
    compute_sample_id,
    deduplicate_records,
    export_dataset_to_parquet,
    stratified_train_test_split,
)
from src.generator import Domain, SourceGenerator, strip_markdown_code_fences
from src.ghidra_runner import DecompilationResult, evaluate_complexity_gate
from src.llm_client import (
    AsyncLLMClient,
    LLMClientError,
    build_strict_json_schema,
    extract_json_object,
    is_rate_limit_error,
)
from src.reconstructor import CodeReconstructor, ReconstructionResult


class _FakeLLMClient(AsyncLLMClient):
    """In-memory stub LLM client for deterministic offline testing."""

    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__(PipelineConfig(llm_api_key="test-key"))
        self.payload = payload
        self.captured_prompts: list[str] = []

    async def complete_json(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[BaseModel],
        temperature: float = 0.2,
        max_tokens: int = 8192,
        reasoning_effort: str | None = None,
    ) -> Any:
        _ = (model, system_prompt, temperature, max_tokens, reasoning_effort)
        self.captured_prompts.append(user_prompt)
        return response_model.model_validate(self.payload)


def _make_record(
    *,
    source_group_id: str = "src00000_binary_parser_c",
    domain: str = "binary_parser",
    source_lang: str = "c",
    arch: str = "x86_64",
    opt_level: str = "-O3",
    pseudo_c: str = "void FUN_00101000(long param_1) { return; }",
) -> DatasetRecord:
    return DatasetRecord(
        id=compute_sample_id(pseudo_c, arch, opt_level),
        source_group_id=source_group_id,
        domain=domain,
        source_lang=source_lang,
        arch=arch,
        opt_level=opt_level,
        ghidra_pseudo_c=pseudo_c,
        disassembly="0x0000: ret",
        reasoning_trace="Deduced void return and single pointer argument.",
        reconstructed_code="int32_t target_fn(const uint8_t *i, size_t n, uint8_t *o, size_t *m) { return 0; }",
        original_code="int32_t target_fn(const uint8_t *i, size_t n, uint8_t *o, size_t *m) { return 0; }",
        fuzz_tests_passed=2000,
        asan_ubsan_clean=True,
        disasm_instructions=48,
        branch_count=6,
        difficulty="medium",
    )


def test_extract_json_object_and_fence_stripping() -> None:
    assert extract_json_object('{"a": 1}') == {"a": 1}
    assert extract_json_object('Here is JSON:\n```json\n{"k": "v"}\n```') == {"k": "v"}
    with pytest.raises(LLMClientError):
        extract_json_object("not json at all")

    fenced = "```c\nint32_t target_fn(void) { return 0; }\n```"
    assert strip_markdown_code_fences(fenced) == "int32_t target_fn(void) { return 0; }\n"


def test_deduplication_removes_exact_and_structural_duplicates() -> None:
    r1 = _make_record(pseudo_c="int FUN_00101100(int uVar1) { return uVar1 + 0x10; }")
    r2 = _make_record(pseudo_c="int FUN_00101100(int uVar1) { return uVar1 + 0x10; }")
    # Same structure with different Ghidra auto-names and hex address
    r3 = _make_record(pseudo_c="int FUN_00109999(int uVar7) { return uVar7 + 0x20; }")
    r4 = _make_record(pseudo_c="int FUN_00102200(int uVar1) { return uVar1 * 3; }")

    deduped = deduplicate_records([r1, r2, r3, r4])
    assert len(deduped) == 2
    assert deduped[0].id == r1.id
    assert deduped[1].id == r4.id


def test_stratified_split_and_parquet_export(tmp_path: Path) -> None:
    records: list[DatasetRecord] = []
    for domain in ("binary_parser", "crypto"):
        for lang in ("c", "zig"):
            for group_idx in range(10):
                gid = f"src{group_idx:03d}_{domain}_{lang}"
                for arch in ("x86_64", "aarch64"):
                    records.append(
                        _make_record(
                            source_group_id=gid,
                            domain=domain,
                            source_lang=lang,
                            arch=arch,
                            pseudo_c=f"int FUN_{group_idx}(int x) {{ return x + {group_idx} * {len(domain) + len(lang)}; }}",
                        )
                    )

    train, test = stratified_train_test_split(records, test_ratio=0.1)
    assert len(train) == 72
    assert len(test) == 8
    # Zero data leakage: no source_group_id appears in both train and test
    assert {r.source_group_id for r in train}.isdisjoint({r.source_group_id for r in test})

    summary = export_dataset_to_parquet(records, tmp_path, test_ratio=0.1)
    assert summary.train_count == 72
    assert summary.test_count == 8
    assert summary.train_parquet.is_file()
    assert summary.test_parquet.is_file()

    train_table = pq.read_table(summary.train_parquet)
    test_table = pq.read_table(summary.test_parquet)
    assert train_table.schema.equals(PARQUET_SCHEMA)
    assert test_table.schema.equals(PARQUET_SCHEMA)
    assert train_table.num_rows == 72
    assert test_table.num_rows == 8


def test_checkpoint_store_roundtrip(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "state.sqlite3")
    rec = _make_record()

    assert store.get_status("job_1") is None
    store.record_success("job_1", rec)
    store.record_failure(
        job_key="job_2",
        domain="crypto",
        source_lang="c",
        arch="x86_64",
        opt_level="-O3",
        stage="fuzz",
        message="Output mismatch at case #4",
    )

    assert store.get_status("job_1") == "verified"
    assert store.get_status("job_2") == "failed"

    loaded = store.load_verified_records()
    assert len(loaded) == 1
    assert loaded[0].id == rec.id

    stats = store.summary_stats()
    assert stats["verified"] == 1
    assert stats["failed"] == 1
    assert stats["fail_fuzz"] == 1

    assert store.get_cached_source("src00000_binary_parser_c") is None
    store.save_cached_source(
        source_group_id="src00000_binary_parser_c",
        domain="binary_parser",
        source_lang="c",
        source_code="int32_t target_fn(void) { return 0; }",
    )
    assert (
        store.get_cached_source("src00000_binary_parser_c")
        == "int32_t target_fn(void) { return 0; }"
    )


def test_build_job_plan_distribution() -> None:
    jobs = build_job_plan(
        num_samples=20,
        domains=[Domain.BINARY_PARSER, Domain.CRYPTO],
        langs=[SourceLang.C, SourceLang.RUST],
        archs=[Architecture.X86_64, Architecture.AARCH64],
        opt_levels=[OptLevel.O2, OptLevel.O3],
    )
    assert len(jobs) == 20
    assert len({j.job_key for j in jobs}) == 20


def test_generator_and_reconstructor_with_mock_llm() -> None:
    async def _run() -> None:
        gen_client = _FakeLLMClient(
            {
                "title": "TLV Checksum Parser",
                "summary": "Parses TLV frames and returns a checksum.",
                "source_code": "```c\nint32_t target_fn(const uint8_t *i, size_t n, uint8_t *o, size_t *m) { return 0; }\n```",
            }
        )
        generator = SourceGenerator(gen_client, PipelineConfig())
        sample = await generator.generate(Domain.BINARY_PARSER, SourceLang.C, sample_index=0)
        assert "target_fn" in sample.source_code
        assert not sample.source_code.startswith("```")

        recon_client = _FakeLLMClient(
            {
                "reasoning_trace": "Step 1: Analyzed param_1 pointer arithmetic and unsigned comparisons.",
                "reconstructed_code": "int32_t target_fn(const uint8_t *i, size_t n, uint8_t *o, size_t *m) { return 0; }",
            }
        )
        reconstructor = CodeReconstructor(recon_client, PipelineConfig())
        decomp = DecompilationResult(
            decompiled_c="undefined8 FUN_00101000(void) { return 0; }",
            disassembly="0x0000: xor eax, eax\n0x0002: ret",
            ghidra_signature="undefined8 FUN_00101000(void)",
            entry_address="0x101000",
            image_base="0x100000",
            target_offset="0x1000",
            elapsed_seconds=1.2,
        )
        recon = await reconstructor.reconstruct(
            decomp,
            source_lang=SourceLang.C,
            arch=Architecture.X86_64,
            opt_level=OptLevel.O3,
        )
        assert "target_fn" in recon.reconstructed_code
        assert "FUN_00101000" in recon_client.captured_prompts[0]

    asyncio.run(_run())


def test_codex_strict_schema_and_disk_guard(tmp_path: Path) -> None:
    schema = build_strict_json_schema(ReconstructionResult)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"reasoning_trace", "reconstructed_code"}
    assert get_free_disk_gb(tmp_path) >= 0.0


def test_complexity_gate_rejects_trivial_and_accepts_rich_decomp() -> None:
    cfg = PipelineConfig()
    trivial = DecompilationResult(
        decompiled_c="int FUN_00101000(int x) {\n  return x + 1;\n}",
        disassembly="0x0000: lea eax, [rdi + 1]\n0x0003: ret",
        ghidra_signature="int FUN_00101000(int)",
        entry_address="0x101000",
        image_base="0x100000",
        target_offset="0x1000",
        elapsed_seconds=0.5,
    )
    ok_trivial = evaluate_complexity_gate(trivial, cfg)
    assert ok_trivial.passed is False
    assert "Too trivial" in ok_trivial.reason

    rich_disasm = "\n".join(
        [f"0x{i * 4:04x}: {'jne 0x100' if i % 8 == 0 else 'add eax, edx'}" for i in range(45)]
    )
    rich_c = "\n".join([f"  acc = (acc ^ in_buf[{i}]) * 0x01000193U;" for i in range(25)])
    rich = DecompilationResult(
        decompiled_c=f"int FUN_00101000(void) {{\n{rich_c}\n  return acc;\n}}",
        disassembly=rich_disasm,
        ghidra_signature="int FUN_00101000(void)",
        entry_address="0x101000",
        image_base="0x100000",
        target_offset="0x1000",
        elapsed_seconds=0.5,
    )
    ok_rich = evaluate_complexity_gate(rich, cfg)
    assert ok_rich.passed is True
    assert ok_rich.difficulty == "medium"
    assert ok_rich.disasm_instructions == 45
    assert is_rate_limit_error("HTTP 429 Too Many Requests: usage limit reached") is True
    assert is_rate_limit_error("syntax error on line 3") is False


def test_openrouter_endpoint_resolution() -> None:
    cfg = PipelineConfig(
        llm_backend=LLMBackend.OPENROUTER,
        openrouter_api_key="sk-or-test-key",
    )
    client = AsyncLLMClient(cfg)
    base_url, api_key, headers = client._resolve_http_endpoint()
    assert base_url == "https://openrouter.ai/api/v1"
    assert api_key == "sk-or-test-key"
    assert headers["Authorization"] == "Bearer sk-or-test-key"
    assert "HTTP-Referer" in headers
    assert headers["X-Title"] == "OpenDecompile"


def test_v2_domains_and_multicompiler_job_plan() -> None:
    assert len(Domain) == 12
    jobs = build_job_plan(
        num_samples=20,
        domains=[Domain.COMPRESSION, Domain.NETWORK_PROTOCOLS],
        langs=[SourceLang.C],
        archs=[Architecture.X86_64, Architecture.AARCH64],
        opt_levels=[OptLevel.O1, OptLevel.OS, OptLevel.O3],
        start_index=10,
    )
    assert len(jobs) == 20
    compilers_x86 = {j.compiler.value for j in jobs if j.arch == Architecture.X86_64}
    assert compilers_x86 == {"clang", "gcc"}
    assert jobs[0].sample_index == 10


def test_load_config_precedence_and_dotenv_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    toml_file = tmp_path / "run.toml"
    toml_file.write_text(
        "\n".join(
            [
                "num_samples = 42",
                'generator_model = "toml-gen"',
                'reconstructor_model = "toml-rec"',
                "llm_workers = 4",
                'opt_levels = ["O2", "-Os"]',
                "min_disasm_instructions = 55",
            ]
        ),
        encoding="utf-8",
    )
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "OPENROUTER_API_KEY=sk-or-from-dotenv",
                "GHIDRA_RE_GENERATOR_MODEL=dotenv-gen",
                "GHIDRA_RE_LLM_WORKERS=6",
                "GHIDRA_RE_LANGS=c,rust",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GHIDRA_RE_OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("GHIDRA_RE_LLM_WORKERS", "12")

    cfg = load_config(
        toml_file,
        cli_overrides={"reconstructor_model": "cli-rec", "num_samples": None},
        env_file=env_file,
    )
    # TOML wins over default
    assert cfg.num_samples == 42
    assert cfg.min_disasm_instructions == 55
    assert cfg.opt_levels == [OptLevel.O2, OptLevel.OS]
    # .env wins over TOML (and bare OPENROUTER_API_KEY works without GHIDRA_RE_ prefix)
    assert cfg.openrouter_api_key == "sk-or-from-dotenv"
    assert cfg.generator_model == "dotenv-gen"
    assert cfg.langs == [SourceLang.C, SourceLang.RUST]
    # Shell env wins over .env
    assert cfg.llm_workers == 12
    # CLI wins over everything
    assert cfg.reconstructor_model == "cli-rec"

    # Secrets are masked in redacted summary
    summary = dict(cfg.redacted_summary_rows())
    assert summary["OpenRouter API Key"] == "***set***"
    assert "sk-or-from-dotenv" not in str(summary)
    assert summary["LLM API Key"] == "(not set)"


def test_load_config_errors_and_starter_presets(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.toml", env_file=None)

    bad_toml = tmp_path / "bad.toml"
    bad_toml.write_text("not_a_real_setting = 123\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown config key"):
        load_config(bad_toml, env_file=None)

    repo_root = Path(__file__).resolve().parent.parent
    presets = sorted((repo_root / "configs").glob("*.toml"))
    assert {p.name for p in presets} == {
        "full.toml",
        "local_ollama.toml",
        "opencode_free.toml",
        "smoke.toml",
    }
    for preset in presets:
        loaded = load_config(preset, env_file=None)
        assert loaded.num_samples >= 1
        assert loaded.resolved_llm_workers >= 1
        assert loaded.resolved_cpu_workers >= 1


def test_opt_level_normalization_cli_and_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert normalize_opt_level("O2") == OptLevel.O2
    assert normalize_opt_level("-o3") == OptLevel.O3
    assert normalize_opt_level("os") == OptLevel.OS
    with pytest.raises(ValueError):
        normalize_opt_level("O9")

    toml_file = tmp_path / "preset.toml"
    toml_file.write_text(
        'num_samples = 6\nlangs = ["c"]\nabi_kind = "buffer"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GHIDRA_RE_LLM_API_KEY", "super-secret-value")

    args = parse_args(
        [
            "--config",
            str(toml_file),
            "--opt-levels",
            "O2",
            "Os",
            "--model",
            "shared-model",
            "--output-dir",
            str(tmp_path / "out"),
            "--dry-run",
        ]
    )
    cfg = build_config_from_args(args)
    assert cfg.num_samples == 6
    assert cfg.abi_kind == AbiKind.BUFFER
    assert cfg.opt_levels == [OptLevel.O2, OptLevel.OS]
    assert cfg.generator_model == "shared-model"
    assert cfg.reconstructor_model == "shared-model"

    # Leading-dash form also works with '='
    args_dash = parse_args(["--opt-levels=-O3"])
    assert args_dash.opt_levels == [OptLevel.O3]

    asyncio.run(run_pipeline(args))
    captured = capsys.readouterr().out
    assert "Resolved Configuration" in captured
    assert "super-secret-value" not in captured
    assert "***set***" in captured


def test_ui_server_readonly_and_wal_mode(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from src.ui_server import create_app

    # Missing DB returns empty state without creating checkpoints.sqlite3
    client = TestClient(create_app(output_dir=tmp_path, web_dist=tmp_path / "no-dist"))
    assert client.get("/api/health").json() == {"status": "ok"}
    empty = client.get("/api/overview").json()
    assert empty["db_exists"] is False
    assert not (tmp_path / "checkpoints.sqlite3").exists()

    # Populate via CheckpointStore (verifies WAL mode and concurrent read-only access)
    store = CheckpointStore(tmp_path / "checkpoints.sqlite3")
    with store._connect() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"

    rec = _make_record(domain="crypto", source_lang="rust", arch="aarch64", opt_level="-O2")
    store.record_success("job_ok", rec)
    store.record_failure(
        job_key="job_bad",
        domain="binary_parser",
        source_lang="c",
        arch="x86_64",
        opt_level="-O3",
        stage="fuzz",
        message="Mismatch at case 7",
    )

    ov = client.get("/api/overview").json()
    assert ov["db_exists"] is True
    assert ov["verified"] == 1
    assert ov["failed"] == 1
    assert ov["fuzz_pass_rate"] == 50.0
    assert ov["stages"]["fuzz"] == 1

    samples = client.get("/api/samples", params={"lang": "rust"}).json()
    assert samples["total"] == 1
    assert samples["items"][0]["job_key"] == "job_ok"

    detail = client.get("/api/samples/job_ok").json()
    assert detail["original_code"] == rec.original_code
    assert client.get("/api/samples/does_not_exist").status_code == 404

    failures = client.get("/api/failures", params={"stage": "fuzz"}).json()
    assert failures["total"] == 1
    assert failures["items"][0]["error_message"] == "Mismatch at case 7"

    # In-flight running status & stage transitions
    store.record_running(
        job_key="job_live",
        domain="crypto",
        source_lang="c",
        arch="x86_64",
        opt_level="-O2",
        stage="ghidra",
    )
    # Must never overwrite an already-verified record
    store.record_running(
        job_key="job_ok",
        domain="crypto",
        source_lang="rust",
        arch="aarch64",
        opt_level="-O2",
        stage="compile",
    )
    assert store.get_status("job_ok") == "verified"
    assert store.get_status("job_live") == "running"

    ov_live = client.get("/api/overview").json()
    assert ov_live["running"] == 1
    assert ov_live["total"] == 2
    assert ov_live["fuzz_pass_rate"] == 50.0
    assert [r["job_key"] for r in ov_live["active"]] == ["job_live"]
    assert ov_live["active"][0]["current_stage"] == "ghidra"
    assert "job_live" not in [r["job_key"] for r in ov_live["recent"]]

    # Stage advances and clears on completion
    store.record_running(
        job_key="job_live",
        domain="crypto",
        source_lang="c",
        arch="x86_64",
        opt_level="-O2",
        stage="fuzz",
    )
    assert client.get("/api/overview").json()["active"][0]["current_stage"] == "fuzz"
    store.record_failure(
        job_key="job_live",
        domain="crypto",
        source_lang="c",
        arch="x86_64",
        opt_level="-O2",
        stage="fuzz",
        message="timeout",
    )
    assert client.get("/api/overview").json()["running"] == 0

    # Stale running cleanup (zero schema change)
    store.record_running(
        job_key="job_stale",
        domain="crypto",
        source_lang="c",
        arch="x86_64",
        opt_level="-O2",
        stage="compile",
    )
    assert store.clear_stale_running() == 1
    assert store.get_status("job_stale") is None

    # Siblings by source_group_id, pass-rate matrices, throughput, and grouped failures
    rec_sib = _make_record(
        source_group_id=rec.source_group_id,
        domain="crypto",
        source_lang="rust",
        arch="x86_64",
        opt_level="-O3",
        pseudo_c="void FUN_00102000(long param_1) { return; }",
    )
    store.record_success("job_ok_sib", rec_sib)
    detail_with_sibs = client.get("/api/samples/job_ok").json()
    assert {s["job_key"] for s in detail_with_sibs["siblings"]} == {"job_ok", "job_ok_sib"}

    ov_full = client.get("/api/overview").json()
    assert ov_full["throughput_per_min"] is not None and ov_full["throughput_per_min"] > 0
    assert len(ov_full["matrix_lang_opt"]) >= 2
    assert len(ov_full["matrix_lang_arch"]) >= 2

    store.record_failure(
        job_key="job_bad_2",
        domain="binary_parser",
        source_lang="c",
        arch="x86_64",
        opt_level="-O3",
        stage="fuzz",
        message="Mismatch at case 42",
    )
    grouped = client.get("/api/failures/grouped").json()
    assert grouped["total_failures"] == 3
    assert grouped["groups"][0]["count"] == 2
    assert grouped["groups"][0]["signature"] == "Mismatch at case <n>"


def test_reconstructor_repair_feedback_and_new_cli_flags() -> None:
    args = parse_args(["--export-every", "25", "--max-repair-attempts", "1"])
    cfg = build_config_from_args(args)
    assert cfg.export_every == 25
    assert cfg.max_repair_attempts == 1

    async def _run() -> None:
        recon_client = _FakeLLMClient(
            {
                "reasoning_trace": "Fixed off-by-one boundary condition from fuzz failure.",
                "reconstructed_code": "int32_t target_fn(const uint8_t *i, size_t n, uint8_t *o, size_t *m) { return 0; }",
            }
        )
        reconstructor = CodeReconstructor(recon_client, PipelineConfig())
        decomp = DecompilationResult(
            decompiled_c="undefined8 FUN_00101000(void) { return 0; }",
            disassembly="0x0000: xor eax, eax\n0x0002: ret",
            ghidra_signature="undefined8 FUN_00101000(void)",
            entry_address="0x101000",
            image_base="0x100000",
            target_offset="0x1000",
            elapsed_seconds=0.5,
        )
        await reconstructor.reconstruct(
            decomp,
            source_lang=SourceLang.C,
            arch=Architecture.X86_64,
            opt_level=OptLevel.O2,
            repair_feedback="Mismatch at case #7: expected 1, got 0",
            previous_code="int32_t target_fn(void) { return 0; }",
        )
        prompt = recon_client.captured_prompts[0]
        assert "Previous Verification Failure" in prompt
        assert "Mismatch at case #7" in prompt

    asyncio.run(_run())


def test_merge_checkpoints_and_dataset_stats(tmp_path: Path) -> None:
    from scripts.dataset_stats import compute_dataset_stats
    from scripts.merge_checkpoints import merge_checkpoint_dbs

    db_a = tmp_path / "shard_a.sqlite3"
    db_b = tmp_path / "shard_b.sqlite3"
    merged = tmp_path / "merged.sqlite3"

    store_a = CheckpointStore(db_a)
    store_b = CheckpointStore(db_b)

    rec1 = _make_record(
        source_group_id="g1", domain="crypto", source_lang="c", arch="x86_64", opt_level="-O2"
    )
    rec2 = _make_record(
        source_group_id="g2",
        domain="compression",
        source_lang="rust",
        arch="aarch64",
        opt_level="-O3",
        pseudo_c="int FUN_00102000(int x) { return x * 2; }",
    )
    store_a.record_failure(
        job_key="job_shared",
        domain="crypto",
        source_lang="c",
        arch="x86_64",
        opt_level="-O2",
        stage="fuzz",
        message="mismatch",
    )
    store_a.save_cached_source(
        source_group_id="g1", domain="crypto", source_lang="c", source_code="/* a */"
    )

    # Shard B has a verified record for job_shared — must win over Shard A's failed row
    store_b.record_success("job_shared", rec1)
    store_b.record_success("job_only_b", rec2)
    store_b.save_cached_source(
        source_group_id="g2", domain="compression", source_lang="rust", source_code="/* b */"
    )

    summary = merge_checkpoint_dbs([db_a, db_b], merged)
    assert summary.sources_merged == 2
    assert summary.runs_inserted == 2
    assert summary.runs_updated == 1
    assert summary.cached_sources_merged == 2

    merged_store = CheckpointStore(merged)
    assert merged_store.get_status("job_shared") == "verified"
    assert merged_store.get_status("job_only_b") == "verified"
    assert merged_store.get_cached_source("g1") == "/* a */"
    assert merged_store.get_cached_source("g2") == "/* b */"

    stats = compute_dataset_stats(merged)
    assert stats["verified"] == 2
    assert stats["failed"] == 0
    assert stats["unique_source_groups"] == 2
    assert stats["by_lang"] == {"c": 1, "rust": 1}
    assert stats["disasm_instructions"]["p50"] == 48

    from scripts.dataset_stats import update_dataset_card

    card = tmp_path / "README.md"
    card.write_text(
        "# Header\n\n<!-- STATS:START -->\nold\n<!-- STATS:END -->\n\n# Footer\n", encoding="utf-8"
    )
    update_dataset_card(card, stats)
    card_text = card.read_text(encoding="utf-8")
    assert "# Header" in card_text and "# Footer" in card_text
    assert "`2` Verified Samples" in card_text
    assert "old" not in card_text


def test_multi_abi_kinds_and_preflight_checks(tmp_path: Path) -> None:
    from scripts.run_pipeline import run_preflight_checks

    args = parse_args(["--abi-kinds", "buffer", "multi_fn_callgraph", "io_vtable"])
    cfg = build_config_from_args(args)
    assert cfg.resolved_abi_kinds == [
        AbiKind.BUFFER,
        AbiKind.MULTI_FN_CALLGRAPH,
        AbiKind.IO_VTABLE,
    ]
    jobs = build_job_plan(
        num_samples=6,
        domains=[Domain.BINARY_PARSER],
        langs=[SourceLang.RUST],
        archs=[Architecture.X86_64],
        opt_levels=[OptLevel.O2],
        abi_kinds=cfg.resolved_abi_kinds,
    )
    assert [j.abi_kind for j in jobs[:3]] == [
        AbiKind.BUFFER,
        AbiKind.MULTI_FN_CALLGRAPH,
        AbiKind.IO_VTABLE,
    ]

    checks = dict((name, ok) for name, ok, _ in run_preflight_checks(cfg, tmp_path))
    assert "Ghidra analyzeHeadless" in checks
    assert "Free disk space" in checks
    assert checks["Free disk space"] is True


def test_export_chat_eval_summary_and_compiler_flags(tmp_path: Path) -> None:
    import json

    from scripts.eval_model import EvalSampleResult, summarize_eval_results
    from scripts.export_chat import export_chat_jsonl

    store = CheckpointStore(tmp_path / "checkpoints.sqlite3")
    rec = _make_record(domain="crypto", source_lang="c", arch="x86_64", opt_level="-O2")
    store.record_success("job_chat", rec)

    openai_out = tmp_path / "chat_openai.jsonl"
    assert export_chat_jsonl(tmp_path / "checkpoints.sqlite3", openai_out) == 1
    row = json.loads(openai_out.read_text(encoding="utf-8").strip())
    assert [m["role"] for m in row["messages"]] == ["system", "user", "assistant"]
    assert "<think>" in row["messages"][2]["content"]
    assert "```c" in row["messages"][2]["content"]

    sharegpt_out = tmp_path / "chat_sharegpt.jsonl"
    assert (
        export_chat_jsonl(
            tmp_path / "checkpoints.sqlite3",
            sharegpt_out,
            chat_format="sharegpt",
            include_think_tags=False,
        )
        == 1
    )
    sg = json.loads(sharegpt_out.read_text(encoding="utf-8").strip())
    assert [m["from"] for m in sg["conversations"]] == ["system", "human", "gpt"]
    assert "<think>" not in sg["conversations"][2]["value"]

    eval_summary = summarize_eval_results(
        [
            EvalSampleResult("1", "crypto", "c", "x86_64", "-O2", "medium", "passed"),
            EvalSampleResult(
                "2", "crypto", "c", "x86_64", "-O3", "hard", "failed_fuzz", "mismatch"
            ),
            EvalSampleResult("3", "crypto", "c", "x86_64", "-O2", "easy", "skipped_compile", "err"),
        ]
    )
    assert eval_summary["evaluated"] == 2
    assert eval_summary["passed"] == 1
    assert eval_summary["pass_at_1"] == 50.0
    assert eval_summary["skipped_compile"] == 1

    cfg = PipelineConfig(
        omit_frame_pointer=True,
        enable_lto=True,
        extra_c_flags="-fno-unwind-tables,-fvisibility=hidden",  # type: ignore[arg-type]
    )
    assert cfg.omit_frame_pointer is True
    assert cfg.enable_lto is True
    assert cfg.extra_c_flags == ["-fno-unwind-tables", "-fvisibility=hidden"]


def test_corpus_obfuscation_decompilers_leaderboard_grpo_and_playground(tmp_path: Path) -> None:
    import base64

    from examples.train_grpo import extract_code_from_completion
    from scripts.render_leaderboard import render_leaderboard_markdown
    from src.config import DecompilerBackend
    from src.corpus_seeder import load_corpus_seeds
    from src.decompiler_backends import AngrDecompiler, Radare2Decompiler, create_decompiler
    from src.ghidra_runner import GhidraRunner
    from src.obfuscator import obfuscate_c_source

    # 1. Corpus seeder
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    (corpus_dir / "good.c").write_text("int32_t target_fn(void) { return 0; }\n", encoding="utf-8")
    (corpus_dir / "skip.c").write_text("int helper(void) { return 1; }\n", encoding="utf-8")
    seeds = load_corpus_seeds(corpus_dir, langs=[SourceLang.C])
    assert len(seeds) == 1
    assert seeds[0].path.name == "good.c"

    # 2. Deterministic obfuscation
    orig_c = "int32_t target_fn(const uint8_t *in_buf, size_t in_len) {\n    return 0;\n}\n"
    obf1 = obfuscate_c_source(orig_c, seed_key="k1")
    obf2 = obfuscate_c_source(orig_c, seed_key="k1")
    assert obf1 == obf2
    assert "_obf_p" in obf1

    # 3. Multi-decompiler backend factory
    assert isinstance(create_decompiler(PipelineConfig()), GhidraRunner)
    assert isinstance(
        create_decompiler(PipelineConfig(decompiler_backend=DecompilerBackend.RADARE2)),
        Radare2Decompiler,
    )
    assert isinstance(
        create_decompiler(PipelineConfig(decompiler_backend=DecompilerBackend.ANGR)),
        AngrDecompiler,
    )

    # 4. Leaderboard renderer
    md = render_leaderboard_markdown(
        [
            {
                "model": "model-a",
                "summary": {"evaluated": 2, "pass_at_1": 50.0},
                "results": [
                    {"arch": "x86_64", "source_lang": "c", "opt_level": "-O2", "status": "passed"},
                    {
                        "arch": "aarch64",
                        "source_lang": "rust",
                        "opt_level": "-O3",
                        "status": "failed_fuzz",
                    },
                ],
            }
        ]
    )
    assert "`model-a`" in md
    assert "**50.0%**" in md

    # 5. GRPO completion code extraction
    extracted = extract_code_from_completion(
        "<think>step 1</think>\n```c\nint32_t target_fn(void) { return 0; }\n```"
    )
    assert extracted == "int32_t target_fn(void) { return 0; }"

    # 6. Playground read-only default (403 when disabled) & PE/ELF format detection
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from src.ui_server import _detect_binary_format, create_app

    assert _detect_binary_format(b"MZ\x90\x00") == "PE (.exe/.dll)"
    assert _detect_binary_format(b"\x7fELF\x02\x01") == "ELF (.so/.o/bin)"

    client = TestClient(
        create_app(output_dir=tmp_path, web_dist=tmp_path / "no-dist", enable_playground=False)
    )
    st = client.get("/api/playground/status").json()
    assert st["enabled"] is False
    assert ".exe" in st["supported_formats"]

    resp = client.post(
        "/api/playground/analyze",
        json={"filename": "test.exe", "content_b64": base64.b64encode(b"MZ\x90\x00").decode()},
    )
    assert resp.status_code == 403


def test_opencode_cli_ndjson_and_zen_endpoint() -> None:
    from src.llm_client import extract_opencode_json_text

    ndjson = "\n".join(
        [
            '{"type":"step_start","part":{}}',
            '{"type":"text","part":{"text":"{\\"title\\": \\"demo\\", "}}',
            '{"type":"text","part":{"text":"\\"summary\\": \\"ok\\"}"}}',
            '{"type":"step_finish","part":{}}',
        ]
    )
    extracted = extract_opencode_json_text(ndjson)
    assert extract_json_object(extracted) == {"title": "demo", "summary": "ok"}

    # Plain JSON fallback
    assert extract_opencode_json_text('{"a": 1}') == '{"a": 1}'

    # OpenCode Zen HTTP endpoint resolution
    cfg = PipelineConfig(
        llm_backend=LLMBackend.OPENCODE_ZEN,
        opencode_api_key="oc-zen-test-key",
    )
    client = AsyncLLMClient(cfg)
    base_url, api_key, headers = client._resolve_http_endpoint()
    assert base_url == "https://opencode.ai/zen/v1"
    assert api_key == "oc-zen-test-key"
    assert headers["Authorization"] == "Bearer oc-zen-test-key"
