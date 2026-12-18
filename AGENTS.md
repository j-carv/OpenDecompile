# AGENTS.md — OpenDecompile

Guidance for coding agents and contributors working on [`j-carv/OpenDecompile`](https://github.com/j-carv/OpenDecompile), the automated synthetic dataset pipeline behind [`FL4KWasTaken/OpenDecompile-Reasoning`](https://huggingface.co/datasets/FL4KWasTaken/OpenDecompile-Reasoning).

---

## 1. Mission & Core Architecture

OpenDecompile produces **empirically verified** decompilation and reverse-engineering reasoning datasets. **No unverified LLM output may ever be exported.** Every accepted row passes:

1. **Canonical Source Generation (`src/generator.py`):** Self-contained, multi-function (`noinline` call-graph) modules in **C11, C++20, Rust 2021, and Zig 0.13** across **12 domains / 72 topics**.
2. **Multi-Compiler / Multi-Arch Compilation (`src/compiler.py`):** `x86_64` (**GCC + Clang**) and `aarch64` (**GCC**), plus `rustc` and `zig`, across **`-O0`, `-O1`, `-Os`, `-O2`, `-O3`**, recording the exact `target_fn` offset before `strip --strip-all`.
3. **Headless Decompilation (`src/ghidra_runner.py`, `src/decompiler_backends.py`, `src/ghidra_scripts/`):** Extracts stripped pseudo-C and relative-offset disassembly (Ghidra Headless 11.2.1 default; optional radare2/angr backends) and enforces the anti-triviality complexity gate (`disasm_instructions`, `branch_count`, `difficulty`).
4. **Reconstruction (`src/reconstructor.py`):** Receives **only** stripped pseudo-C, disassembly, ISA, opt level, and ABI contract (zero leakage of `original_code`). Produces `reasoning_trace` + `reconstructed_code`.
5. **Differential Fuzzing Oracle (`src/fuzzer_oracle.py`):** Runs **2,000 inputs** (200 deterministic edge cases + 1,800 ChaCha8 pseudo-random inputs) in isolated C harnesses — `-fsanitize=address,undefined` for C/C++, runtime safety checks for Rust/Zig, and `qemu-aarch64` for ARM64 — comparing return code, `*out_len`, and `out_buf` bit-for-bit.
6. **Checkpointing & Export (`src/exporter.py`):** SQLite WAL store (`checkpoints.sqlite3` + `source_cache`), exact SHA-256 + structural fingerprint deduplication, **zero-leakage** `train`/`test` splitting grouped by `source_group_id`, and atomic `zstd` Parquet + JSONL export.
7. **Live WebUI (`src/ui_server.py`, `web/`):** Read-only FastAPI + Vite/React/TypeScript/shadcn monitor and sample inspector (`mode=ro`, `PRAGMA query_only = ON`).

---

## 2. Mandatory Pre-Commit & CI Gate (STRICT)

CI (`.github/workflows/ci.yml`) runs three jobs: **`test`**, **`lint`**, and **`web`**. **Before committing or pushing ANY change**, you MUST run and pass the relevant checks locally (or inside Docker):

```bash
# 1. Lint & formatting (REQUIRED for every Python change — CI enforces both!)
ruff check --output-format=github .
ruff format --check .

# Auto-fix formatting / safe lint issues when needed:
ruff check --fix .
ruff format .

# 2. Python unit tests (REQUIRED for every Python/config change)
pytest tests/test_pipeline.py

# 3. Frontend build (REQUIRED whenever touching web/)
cd web && npm ci && npm run build
```

> **Via Docker on Windows (if Python/ruff isn't installed locally):**
> ```powershell
> docker run --rm -v "${PWD}:/workspace" ghidra-re-dataset ruff check .
> docker run --rm -v "${PWD}:/workspace" ghidra-re-dataset ruff format --check .
> docker run --rm -v "${PWD}:/workspace" ghidra-re-dataset pytest tests/test_pipeline.py
> ```

**Never push code that fails `ruff check .` or `ruff format --check .`.**

---

## 3. Critical Invariants (Do Not Break)

- **Jython 2.7 in `src/ghidra_scripts/`:** `ExportDecomp.py` and `FastPreAnalysis.py` execute inside Ghidra's built-in **Jython 2.7** runtime. Do **NOT** use f-strings, Python 3 type annotations, `pathlib`, or Python 3-only syntax there. (`pyproject.toml` excludes `src/ghidra_scripts` from ruff/mypy for this reason.)
- **Prompt templating safety:** Always use `.replace("{key}", value)` instead of `str.format(...)` when interpolating `prompts/*.md` — the templates contain literal JSON/C braces `{}`.
- **Zero leakage to `CodeReconstructor`:** Never pass `original_code`, domain title, or symbol names into `prompts/reconstruct.md` or `CodeReconstructor.reconstruct()`.
- **Zero leakage in `train`/`test` splits:** Always split by `source_group_id` so all compiler/arch/opt variants of an algorithm land in the same split.
- **`target_fn` ABI contracts:**
  - C11: `int32_t target_fn(const uint8_t *in_buf, size_t in_len, uint8_t *out_buf, size_t *out_len);`
  - C++20: MUST include `extern "C"` (otherwise C++ name mangling breaks `dlsym` and linking).
  - Rust 2021: `#[no_mangle] pub unsafe extern "C" fn target_fn(...) -> i32`
  - Zig 0.13: `export fn target_fn(...) i32` (never use Zig 0.14's `callconv(.c)` when targeting Zig 0.13).
- **Starter presets test:** Whenever you add or remove a `.toml` file under `configs/`, update `test_load_config_errors_and_starter_presets` in `tests/test_pipeline.py`.
- **SQLite concurrency & OneDrive safety:** Keep `timeout=30.0`, `PRAGMA busy_timeout = 30000`, `PRAGMA synchronous = NORMAL`, `PRAGMA journal_mode = WAL`, and `_run_with_retry` in `CheckpointStore` (`src/exporter.py`). The WebUI must **always** open SQLite strictly read-only.
- **No secrets in git or Linux containers:**
  - Never commit `.env`, `auth.json`, `output*/`, `*.parquet`, or `*.sqlite3`.
  - On Windows, when running `codex_cli` or `opencode_cli` in Docker, mount **only** `auth.json` (`~/.codex/auth.json` or `~/.local/share/opencode/auth.json`) — never mount the entire `~/.codex` or `~/.local/share/opencode` directory (Windows paths and host SQLite `opencode.db` over 9p cause `disk I/O error` in Linux containers).
- **Honest verification wording:** Describe the 2,000-input differential fuzzer + ASan/UBSan as **strong empirical verification**, never as a formal mathematical (SMT) equivalence proof.

---

## 4. LLM Backends & Configuration Precedence

Precedence (highest wins): `CLI flags > shell env vars > .env > --config TOML > defaults` (`src/config.py`).

Supported `llm_backend` values:
- `openai_api`: Any OpenAI-compatible HTTP endpoint (including local Ollama at `http://host.docker.internal:11434/v1`).
- `openrouter`: `https://openrouter.ai/api/v1` with `OPENROUTER_API_KEY` + attribution headers.
- `codex_cli`: Headless `codex exec --output-schema` using an authenticated ChatGPT/Codex session.
- `opencode_cli`: Headless `opencode run --format json` (supports free-tier `opencode/*` and OpenCode Go `opencode-go/*` models).
- `opencode_zen`: `https://opencode.ai/zen/v1` (or `https://opencode.ai/inference/openai/v1`) with `OPENCODE_API_KEY`.

When adding a new backend, update: `LLMBackend` + settings in `src/config.py`, dispatch in `src/llm_client.py`, `scripts/run_docker.ps1`, `README.md`, and unit tests in `tests/test_pipeline.py`.

---

## 5. Git Workflow

- Always run `git pull --rebase origin main` before pushing to avoid clobbering concurrent changes on `main`.
- After any rebase or merge conflict resolution, verify **zero** conflict markers remain (`git diff --check` and grep for `<<<<<<<`).
- Keep commits small, focused, and written in conventional style (`feat:`, `fix:`, `docs:`, `chore:`, `test:`).
- Respect disk & CPU limits on Windows hosts: use `--llm-workers` (network-bound) and `--cpu-workers` (Ghidra/compiler-bound, typically `2–3`), Docker `--cpus`/`--memory` caps, and `--min-free-disk-gb 5.0`.

---

## 6. Common Commands

```powershell
# Build pipeline image
docker build -f docker/Dockerfile -t ghidra-re-dataset .

# Run full test suite (unit + C/C++/Rust/Zig + Ghidra + ASan/UBSan smoke tests)
docker run --rm --cpus 4 --memory 6g ghidra-re-dataset

# Start read-only WebUI (http://127.0.0.1:8000)
docker compose up -d --build ui

# Export Parquet/JSONL snapshot without running new generation
.\scripts\run_docker.ps1 -OutputDir output_v2 -ExportOnly
```
