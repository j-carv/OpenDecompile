<p align="center">
  <img src="assets/logo.png" alt="OpenDecompile logo" width="120">
</p>

<h1 align="center">OpenDecompile</h1>

Automated synthetic dataset generation pipeline for **verified decompilation, type/struct reconstruction, and reverse-engineering reasoning** using **Ghidra Headless**, multi-architecture compilation (**C11, C++20, Rust 2021, Zig 0.13** across `x86_64` and `aarch64`), and **ASan/UBSan differential fuzzing**.

- **Published Dataset (Hugging Face):** [`FL4KWasTaken/OpenDecompile-Reasoning`](https://huggingface.co/datasets/FL4KWasTaken/OpenDecompile-Reasoning)
- **Pipeline Repository (GitHub):** [`j-carv/OpenDecompile`](https://github.com/j-carv/OpenDecompile)
- **License:** [Apache-2.0](LICENSE)

## Pipeline Architecture

Every verified sample goes through a closed-loop deterministic verification cycle:

1. **Canonical Source Generation (`src/generator.py`):** Generates self-contained, high-complexity multi-function call-graph modules (`noinline` helpers) in **C11, C++20, Rust, or Zig** across **12 real-world systems domains** (`binary_parser`, `data_structures`, `crypto`, `math_dsp`, `state_machine`, `compression`, `graph_algorithms`, `network_protocols`, `file_formats`, `emulators_vms`, `os_internals`, `obfuscated_control_flow`) adhering to a deterministic ABI (`target_fn`).
2. **Multi-Compiler, Multi-Arch & Multi-Opt Compilation + Stripping (`src/compiler.py`):** Compiles each source across **`x86_64` and `aarch64`**, mixing **GCC and Clang** on `x86_64` for C/C++ across **`-O0`, `-O1`, `-Os`, `-O2`, and `-O3`**, records the exact entry offset of `target_fn`, and applies `strip --strip-all`.
3. **Ghidra Headless Extraction (`src/ghidra_runner.py` + `src/ghidra_scripts/`):** Runs `analyzeHeadless` with `FastPreAnalysis.py` and `ExportDecomp.py` to extract raw stripped pseudo-C and relative-offset disassembly, then enforces an anti-triviality complexity gate (`disasm_instructions`, `branch_count`, `difficulty`).
4. **Semantic Reconstruction & Reasoning Trace (`src/reconstructor.py`):** Receives **only** the stripped Ghidra pseudo-C, disassembly, ISA, optimization level, and ABI contract, producing a step-by-step `reasoning_trace` and clean reconstructed source code.
5. **Differential Fuzzing Oracle (`src/fuzzer_oracle.py`):** Compiles reconstructed C/C++ with `-fsanitize=address,undefined` (and Rust/Zig with full runtime safety checks) and runs **2,000 inputs** (200 deterministic edge cases + 1,800 ChaCha8 pseudo-random inputs), comparing return value, `*out_len`, and `out_buf` bit-for-bit against the original `.so` (using `qemu-aarch64` for ARM64).
6. **Checkpointing, Deduplication & Parquet Export (`src/exporter.py`):** Persists progress in SQLite (`checkpoints.sqlite3` + `source_cache`), deduplicates by exact SHA-256 and normalized structural fingerprint, performs zero-leakage group-aware `train`/`test` splitting by `source_group_id`, and exports zstd-compressed Parquet files.

## Quickstart (Docker Compose — Recommended)

1. **Create `.env` from the template** and set your backend, API key, and models:

   ```bash
   cp .env.example .env
   ```

2. **Build the image & run the test suite:**

   ```bash
   docker compose build
   docker compose run --rm test
   ```

3. **Preview your resolved config (no API calls):**

   ```bash
   docker compose run --rm pipeline --config configs/smoke.toml --dry-run
   ```

4. **Run the pipeline** (pick a starter preset in `configs/` or pass flags directly):

   ```bash
   # Fast 4-sample sanity run
   docker compose run --rm pipeline --config configs/smoke.toml

   # Full 6,000-sample multi-arch run
   docker compose run --rm pipeline --config configs/full.toml

   # Export a Parquet/JSONL snapshot from output/checkpoints.sqlite3 at any time
   docker compose run --rm export
   ```

> **Windows PowerShell helper:** [`scripts/run_docker.ps1`](scripts/run_docker.ps1) automatically loads `.env`, mounts `./output` and `./configs`, and forwards any extra CLI flags:
>
> ```powershell
> .\scripts\run_docker.ps1 -Config configs/smoke.toml -DryRun
> .\scripts\run_docker.ps1 -Config configs/full.toml -Backend openrouter
> .\scripts\run_docker.ps1 -Backend codex_cli -Config configs/full.toml
> .\scripts\run_docker.ps1 -Config configs/opencode_free.toml -OutputDir output_v2
> .\scripts\run_docker.ps1 -Backend opencode_cli -GeneratorModel opencode-go/deepseek-v4.1-flash -ReconstructorModel opencode-go/deepseek-v4.1-flash
> .\scripts\run_docker.ps1 -ExportOnly
> ```

> **OpenCode CLI (Free Tier & OpenCode Go):** `opencode_cli` runs `opencode run --format json` headlessly.
> - **Free tier:** use `configs/opencode_free.toml` (or run `docker run --rm ghidra-re-dataset opencode models` to list currently available free-tier models such as `opencode/big-pickle`).
> - **OpenCode Go subscription:** target models with the `opencode-go/` prefix (e.g. `opencode-go/deepseek-v4.1-flash`, `opencode-go/kimi-k3`) with your local OpenCode auth or `OPENCODE_API_KEY` (or use `--backend opencode_zen` with `GHIDRA_RE_OPENCODE_ZEN_BASE_URL=https://opencode.ai/inference/openai/v1`).

> **Codex CLI (ChatGPT subscription) via Docker Compose:** Mount `~/.codex/auth.json` read-only:
>
> ```bash
> docker compose run --rm -v "${HOME}/.codex/auth.json:/root/.codex/auth.json:ro" \
>   pipeline --backend codex_cli --config configs/full.toml
> ```

## WebUI (Live Monitor & Inspector)

OpenDecompile includes an optional, **read-only** WebUI built with Vite, React, TypeScript, and shadcn/ui. It runs in its own container/process and opens `output/checkpoints.sqlite3` in strict SQLite read-only mode (`mode=ro`, `PRAGMA query_only = ON`) while the pipeline uses WAL mode—so crashing, stopping, or restarting the UI never affects generation.

- **Overview:** live SSE-streamed verified/failed counts, fuzz pass rate, cached sources, breakdown by language/arch/opt/failure stage, and recent runs.
- **Samples:** filterable verified sample explorer with a split-island inspector comparing `original_code` vs. `reconstructed_code`, Ghidra pseudo-C, disassembly, and `reasoning_trace`.
- **Failures:** filterable failed jobs grouped by stage with full error output.

**Run with Docker Compose** (bound to `127.0.0.1:8000` by default; override with `UI_PORT`):

```bash
docker compose up -d ui
```

**Or run locally for development:**

```bash
pip install -e '.[ui]'
python -m src.ui_server --output-dir output --port 8000

# In a second terminal:
cd web && npm install && npm run dev
```

## Configuration

Every setting in [`src/config.py`](src/config.py) can be configured via **CLI flags**, **environment variables / `.env`**, or a **TOML file** passed with `--config`. Put **secrets** in `.env` and **repeatable run settings** in a `.toml` preset.

**Precedence (highest wins):**

```text
CLI flags  >  shell env vars  >  .env  >  --config TOML  >  defaults
```

- Unknown keys in a `--config` TOML file fail fast with an error (keys are flat and match the field names in `src/config.py`).
- List values in env vars / `.env` accept either comma-separated values (`c,cpp,rust`) or JSON arrays (`["c","cpp","rust"]`).
- Optimization levels accept values with or without a leading dash (`O2`, `-O2`, `Os`). On the CLI, prefer `--opt-levels O2 O3` so `argparse` does not treat `-O2` as a flag.
- Run with `--dry-run` to inspect the full resolved configuration (with API keys masked) and planned job counts before spending tokens.

### Starter Presets (`configs/`)

| Preset | Purpose | Key Overrides |
| --- | --- | --- |
| [`configs/smoke.toml`](configs/smoke.toml) | Fast sanity check of API key & toolchain | 4 samples, `c` / `x86_64` / `O2`, `binary_parser`, 250 fuzz cases |
| [`configs/local_ollama.toml`](configs/local_ollama.toml) | Local Ollama / OpenAI-compatible server | `openai_api` at `host.docker.internal:11434/v1`, `qwen2.5-coder:14b`, 2 LLM / 2 CPU workers |
| [`configs/opencode_free.toml`](configs/opencode_free.toml) | OpenCode CLI free-tier / Go models | `opencode_cli` (`opencode run --format json`), `opencode/big-pickle`, 4 LLM / 3 CPU workers |
| [`configs/full.toml`](configs/full.toml) | Production multi-arch dataset generation | 6,000 samples, all 4 langs, both archs, all 5 opt levels, 20 LLM / 3 CPU workers, 2,000 fuzz cases |

### Common Options

| CLI Flag | Env Var (`GHIDRA_RE_*`) | TOML Key | Default | Description |
| --- | --- | --- | --- | --- |
| `--config PATH` | — | — | `None` | Optional TOML config file |
| `--backend` | `GHIDRA_RE_LLM_BACKEND` | `llm_backend` | `openai_api` | `openai_api`, `openrouter`, `codex_cli`, `opencode_cli`, or `opencode_zen` |
| `--model` | — | — | — | Sets both generator and reconstructor models |
| `--generator-model` | `GHIDRA_RE_GENERATOR_MODEL` | `generator_model` | `gpt-6-luna` | Model for canonical source generation |
| `--reconstructor-model` | `GHIDRA_RE_RECONSTRUCTOR_MODEL` | `reconstructor_model` | `gpt-6-luna` | Model for reasoning trace & reconstruction |
| `--generator-effort` | `GHIDRA_RE_GENERATOR_REASONING_EFFORT` | `generator_reasoning_effort` | `low` | `none`, `low`, `medium`, `high`, `xhigh`, `max` (`codex_cli` & `openrouter`) |
| `--reconstructor-effort` | `GHIDRA_RE_RECONSTRUCTOR_REASONING_EFFORT` | `reconstructor_reasoning_effort` | `medium` | Same choices as above |
| — | `GHIDRA_RE_LLM_BASE_URL` | `llm_base_url` | `https://api.openai.com/v1` | Base URL for `openai_api` backend |
| — | `GHIDRA_RE_LLM_API_KEY` | `llm_api_key` | `""` | API key for `openai_api` backend |
| — | `OPENROUTER_API_KEY` (or `GHIDRA_RE_OPENROUTER_API_KEY`) | `openrouter_api_key` | `""` | API key for `openrouter` backend |
| — | `OPENCODE_API_KEY` (or `GHIDRA_RE_OPENCODE_API_KEY`) | `opencode_api_key` | `""` | API key for `opencode_zen` / `opencode_cli` (optional for free-tier CLI models) |
| `--num-samples` | `GHIDRA_RE_NUM_SAMPLES` | `num_samples` | `100` | Total number of jobs to plan |
| `--start-index` | `GHIDRA_RE_START_INDEX` | `start_index` | `0` | Starting source index (for sharding across machines) |
| `--domains` | `GHIDRA_RE_DOMAINS` | `domains` | all 12 | Subset of the 12 algorithmic domains |
| `--langs` | `GHIDRA_RE_LANGS` | `langs` | `c,cpp,rust,zig` | Source languages to generate |
| `--archs` | `GHIDRA_RE_ARCHS` | `archs` | `x86_64,aarch64` | Target architectures |
| `--opt-levels` | `GHIDRA_RE_OPT_LEVELS` | `opt_levels` | `O0,O1,Os,O2,O3` | Optimization levels (leading `-` optional) |
| `--abi-kind` | `GHIDRA_RE_ABI_KIND` | `abi_kind` | `multi_fn_callgraph` | `buffer`, `multi_fn_callgraph`, or `io_vtable` |
| `--abi-kinds` | `GHIDRA_RE_ABI_KINDS` | `abi_kinds` | `None` | Mix multiple ABI families across sources (overrides `abi_kind`) |
| `--workers` | `GHIDRA_RE_WORKERS` | `workers` | `8` | Base concurrency when split limits aren't set |
| `--llm-workers` | `GHIDRA_RE_LLM_WORKERS` | `llm_workers` | `workers` | Max concurrent LLM / Codex CLI calls |
| `--cpu-workers` | `GHIDRA_RE_CPU_WORKERS` | `cpu_workers` | `min(3, workers)` | Max concurrent Ghidra / compiler / fuzzer tasks |
| `--output-dir` | `GHIDRA_RE_OUTPUT_DIR` | `output_dir` | `output` | Directory for checkpoints, JSONL, and Parquet (`/workspace/output` in Compose) |
| `--test-ratio` | `GHIDRA_RE_TEST_RATIO` | `test_ratio` | `0.1` | Group-aware stratified test split ratio |
| `--retry-failed` | `GHIDRA_RE_RETRY_FAILED` | `retry_failed` | `false` | Retry jobs marked `failed` in `checkpoints.sqlite3` |
| `--no-export-parquet` / `--export-parquet` | `GHIDRA_RE_EXPORT_PARQUET` | `export_parquet` | `true` | Toggle Parquet/JSONL export at completion |
| `--export-every` | `GHIDRA_RE_EXPORT_EVERY` | `export_every` | `0` | Auto-export Parquet/JSONL snapshot every N newly verified samples (`0` disables) |
| `--max-repair-attempts` | `GHIDRA_RE_MAX_REPAIR_ATTEMPTS` | `max_repair_attempts` | `0` | Optional failure-guided self-repair retries when fuzzing/ASan fails (`0`–`3`) |
| `--export-only` | — | — | `false` | Skip generation and export from existing checkpoints |
| `--push-to-hub` | `GHIDRA_RE_PUSH_TO_HUB` | `push_to_hub` | `None` | Upload exported Parquet splits to a HF Hub dataset repo (uses `HF_TOKEN`) |
| `--hub-private` | `GHIDRA_RE_HUB_PRIVATE` | `hub_private` | `false` | Create the HF Hub dataset repo as private |
| `--min-free-disk-gb` | `GHIDRA_RE_MIN_FREE_DISK_GB` | `min_free_disk_gb` | `5.0` | Stop scheduling new jobs below this free disk threshold |
| `--check` | — | — | `false` | Run pre-flight checks (Ghidra, compilers, QEMU, disk, API key) and exit |
| `--dry-run` | — | — | `false` | Print resolved config and job counts, then exit |

<details>
<summary><strong>Advanced Tuning (env vars / TOML)</strong></summary>

Set any of these as a flat key in your TOML file or prefixed with `GHIDRA_RE_` in `.env` / shell environment (e.g., `GHIDRA_RE_MIN_DISASM_INSTRUCTIONS=50`).

#### Quality Gate (post-Ghidra)
| TOML Key | Default | Description |
| --- | --- | --- |
| `min_disasm_instructions` | `35` | Minimum machine instructions in `target_fn` disassembly |
| `min_pseudo_c_lines` | `18` | Minimum non-empty lines of Ghidra pseudo-C |
| `min_branch_instructions` | `3` | Minimum conditional/branch instructions |

#### Differential Fuzzer Oracle
| TOML Key | Default | Description |
| --- | --- | --- |
| `fuzz_deterministic_cases` | `200` | Deterministic edge-case test inputs |
| `fuzz_random_cases` | `1800` | ChaCha8 pseudo-random test inputs |
| `fuzz_seed` | `0x5EEDC0DE20260001` | Deterministic PRNG seed |
| `fuzz_max_input_bytes` | `1024` | Maximum input buffer length |
| `fuzz_max_output_bytes` | `4096` | Maximum output buffer length |
| `fuzz_case_timeout_seconds` | `2.0` | Per-case timeout |
| `fuzz_batch_timeout_seconds` | `30.0` | Full fuzzer batch timeout |
| `fuzz_memory_limit_mb` | `512` | Memory limit for fuzzed harness execution |

#### Timeouts, Retries & Ghidra
| TOML Key | Default | Description |
| --- | --- | --- |
| `llm_timeout_seconds` | `180.0` | Timeout per LLM request |
| `llm_max_retries` | `3` | Retry attempts on transient LLM errors (1–8) |
| `codex_rate_limit_cooldown_seconds` | `60.0` | Base cooldown when Codex CLI hits a rate limit |
| `codex_max_rate_limit_waits` | `10` | Max consecutive rate-limit waits before failing a job |
| `compile_timeout_seconds` | `60` | Timeout per compiler invocation |
| `ghidra_timeout_seconds` | `180` | Hard timeout per `analyzeHeadless` invocation |
| `ghidra_max_callee_depth` | `2` | Max internal callee depth to decompile alongside `target_fn` (0–5) |

#### Paths, Compilers & OpenRouter Attribution
| TOML Key | Default | Description |
| --- | --- | --- |
| `ghidra_install_dir` | `/opt/ghidra` | Root directory of Ghidra installation |
| `ghidra_scripts_dir` | `src/ghidra_scripts` | Directory containing Ghidra post-scripts |
| `prompts_dir` | `prompts` | Directory containing `source_gen.md` and `reconstruct.md` |
| `openrouter_base_url` | `https://openrouter.ai/api/v1` | OpenRouter API base URL |
| `openrouter_site_url` | `https://github.com/j-carv/OpenDecompile` | `HTTP-Referer` header sent to OpenRouter |
| `openrouter_app_name` | `OpenDecompile` | `X-Title` header sent to OpenRouter |
| `codex_cli_bin` | `codex` | Path or binary name for Codex CLI |
| `c_compiler_x86_64` / `c_compiler_x86_64_gcc` / `c_compiler_aarch64` | `clang` / `gcc` / `aarch64-linux-gnu-gcc` | C compiler binaries |
| `cpp_compiler_x86_64` / `cpp_compiler_x86_64_gcc` / `cpp_compiler_aarch64` | `clang++` / `g++` / `aarch64-linux-gnu-g++` | C++ compiler binaries |
| `rust_compiler` / `zig_compiler` | `rustc` / `zig` | Rust and Zig compiler binaries |
| `qemu_aarch64_bin` / `aarch64_sysroot` | `qemu-aarch64` / `/usr/aarch64-linux-gnu` | ARM64 user-mode emulator and sysroot |

#### Docker Compose Limits (`.env` / shell only)
| Env Var | Default | Description |
| --- | --- | --- |
| `DOCKER_CPUS` | `4` | CPU limit applied by `compose.yaml` |
| `DOCKER_MEMORY` | `8g` | Memory limit applied by `compose.yaml` |

</details>

### Recipes

```bash
# 1. C/C++ x86_64 only, optimized builds (-O2 and -O3), 200 samples
docker compose run --rm pipeline \
  --langs c cpp --archs x86_64 --opt-levels O2 O3 --num-samples 200

# 2. Local Ollama (set GHIDRA_RE_LLM_API_KEY=ollama in .env or inline)
docker compose run --rm -e GHIDRA_RE_LLM_API_KEY=ollama \
  pipeline --config configs/local_ollama.toml --num-samples 20

# 3. Stricter complexity gate via env var override
docker compose run --rm \
  -e GHIDRA_RE_MIN_DISASM_INSTRUCTIONS=60 \
  -e GHIDRA_RE_MIN_BRANCH_INSTRUCTIONS=6 \
  pipeline --config configs/smoke.toml

# 4. Shard a 6,000-sample run across two machines (disjoint source indices)
docker compose run --rm pipeline --config configs/full.toml --num-samples 3000 --start-index 0
docker compose run --rm pipeline --config configs/full.toml --num-samples 3000 --start-index 3000

# 5. Export from checkpoints and push to Hugging Face Hub
docker compose run --rm -e HF_TOKEN="hf_..." \
  export --push-to-hub your-user/my-opendecompile --hub-private
```

## Repository Layout

```text
OpenDecompile/
├── compose.yaml                     # Cross-platform Docker Compose (pipeline, export, test, ui)
├── .env.example                     # Template for API keys, backend defaults & optional tuning
├── configs/
│   ├── smoke.toml                   # Fast 4-sample sanity preset
│   ├── local_ollama.toml            # Local Ollama / OpenAI-compatible preset
│   └── full.toml                    # Full 6,000-sample multi-arch preset
├── docker/
│   ├── Dockerfile                   # Ubuntu 24.04 + Ghidra 11.2.1 + OpenJDK 21 + Clang + Rust + Zig + QEMU + Codex CLI
│   └── Dockerfile.ui                # Lightweight multi-stage image for the decoupled read-only WebUI
├── web/                             # Vite + React + TypeScript + shadcn/ui dashboard (islands layout)
├── src/
│   ├── config.py                    # Typed pydantic-settings config + TOML loader
│   ├── ui_server.py                 # Decoupled read-only FastAPI backend + SSE stream
│   ├── compiler.py                  # Multi-arch / multi-opt compiler & stripper (C, C++, Rust, Zig)
│   ├── ghidra_runner.py             # Ghidra Headless wrapper + complexity gate
│   ├── ghidra_scripts/
│   │   ├── FastPreAnalysis.py       # Disables unnecessary analyzers on stripped .so binaries
│   │   └── ExportDecomp.py          # Jython 2.7 script extracting pseudo-C + relative disassembly
│   ├── llm_client.py                # Async client supporting OpenAI-compatible APIs & Codex CLI
│   ├── generator.py                 # Diverse 12-domain source generator
│   ├── reconstructor.py             # Reasoning trace + clean code reconstructor
│   ├── fuzzer_oracle.py             # 2,000-case ChaCha8 differential fuzzer + ASan/UBSan harness
│   └── exporter.py                  # SQLite checkpoints, deduplication, Parquet export & HF Hub upload
├── prompts/
│   ├── source_gen.md                # High-complexity canonical source generation prompt
│   └── reconstruct.md               # Reverse-engineering reasoning & reconstruction prompt
├── scripts/
│   ├── run_pipeline.py              # Async orchestrator with split LLM/CPU workers & disk guard
│   └── run_docker.ps1               # Windows PowerShell wrapper (.env-aware, forwards extra flags)
├── dataset_card/README.md           # Hugging Face Dataset Card
└── tests/
    ├── test_smoke.py                # End-to-end C/C++/Rust/Zig + Ghidra + ASan/UBSan smoke tests
    └── test_pipeline.py             # Unit tests for config, dedup, zero-leakage split, Parquet & checkpoints
```

## Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) and our
[Code of Conduct](CODE_OF_CONDUCT.md) before opening an issue or pull request. To report a
security vulnerability, see [SECURITY.md](SECURITY.md).

## License

Released under the [Apache License 2.0](LICENSE).
