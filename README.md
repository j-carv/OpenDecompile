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

## Repository Layout

```text
OpenDecompile/
├── docker/Dockerfile                # Ubuntu 24.04 + Ghidra 11.2.1 + OpenJDK 21 + Clang + Rust + Zig + QEMU + Codex CLI
├── src/
│   ├── config.py                    # Typed pydantic-settings configuration
│   ├── compiler.py                  # Multi-arch / multi-opt compiler & stripper (C, C++, Rust, Zig)
│   ├── ghidra_runner.py             # Ghidra Headless wrapper + complexity gate
│   ├── ghidra_scripts/
│   │   ├── FastPreAnalysis.py       # Disables unnecessary analyzers on stripped .so binaries
│   │   └── ExportDecomp.py          # Jython 2.7 script extracting pseudo-C + relative disassembly
│   ├── llm_client.py                # Async client supporting OpenAI-compatible APIs & Codex CLI
│   ├── generator.py                 # Diverse 5-domain source generator
│   ├── reconstructor.py             # Reasoning trace + clean code reconstructor
│   ├── fuzzer_oracle.py             # 2,000-case ChaCha8 differential fuzzer + ASan/UBSan harness
│   └── exporter.py                  # SQLite checkpoints, deduplication, Parquet export & HF Hub upload
├── prompts/
│   ├── source_gen.md                # High-complexity canonical source generation prompt
│   └── reconstruct.md               # Reverse-engineering reasoning & reconstruction prompt
├── scripts/
│   ├── run_pipeline.py              # Async orchestrator with split LLM/CPU workers & disk guard
│   └── run_docker.ps1               # Windows PowerShell launcher with resource & auth isolation
├── dataset_card/README.md           # Hugging Face Dataset Card
└── tests/
    ├── test_smoke.py                # End-to-end C/C++/Rust/Zig + Ghidra + ASan/UBSan smoke tests
    └── test_pipeline.py             # Unit tests for dedup, zero-leakage split, Parquet & checkpoints
```

## Quickstart (Docker)

### 1. Build & Run Full Test Suite (14 tests)

```bash
docker build -f docker/Dockerfile -t ghidra-re-dataset .
docker run --rm ghidra-re-dataset
```

### 2. Run Pipeline with OpenRouter

```bash
docker run --rm --cpus 4 --memory 8g \
  -e OPENROUTER_API_KEY="sk-or-v1-your-key" \
  -v "${PWD}/output:/workspace/output" \
  ghidra-re-dataset \
  python -m scripts.run_pipeline \
    --backend openrouter \
    --generator-model "meta-llama/muse-spark-1.3-contributor" \
    --reconstructor-model "meta-llama/muse-spark-1.3-contributor" \
    --generator-effort none \
    --reconstructor-effort medium \
    --num-samples 6000 \
    --llm-workers 20 \
    --cpu-workers 3 \
    --output-dir /workspace/output
```

Or on Windows PowerShell:

```powershell
.\scripts\run_docker.ps1 `
  -Backend openrouter `
  -OpenRouterApiKey "sk-or-v1-your-key" `
  -GeneratorModel "meta-llama/muse-spark-1.3-contributor" `
  -ReconstructorModel "meta-llama/muse-spark-1.3-contributor" `
  -NumSamples 6000
```

### 3. Run Pipeline with Codex CLI (ChatGPT Subscription)

```powershell
.\scripts\run_docker.ps1 -Backend codex_cli -NumSamples 6000 -LlmWorkers 20 -CpuWorkers 3
# Export Parquet snapshot from SQLite checkpoints at any time:
.\scripts\run_docker.ps1 -ExportOnly
```

### 4. Run Pipeline with Any OpenAI-Compatible API / Local Ollama

```bash
docker run --rm --cpus 4 --memory 8g \
  -e GHIDRA_RE_LLM_API_KEY="your-api-key" \
  -e GHIDRA_RE_LLM_BASE_URL="https://api.openai.com/v1" \
  -v "${PWD}/output:/workspace/output" \
  ghidra-re-dataset \
  python -m scripts.run_pipeline \
    --backend openai_api \
    --num-samples 1000 \
    --llm-workers 12 \
    --cpu-workers 3 \
    --output-dir /workspace/output
```
<<<<<<< HEAD

### 3. Run Pipeline via Codex CLI (Windows PowerShell)

```powershell
.\scripts\run_docker.ps1 -NumSamples 6000 -LlmWorkers 20 -CpuWorkers 3
# Export Parquet snapshot from SQLite checkpoints at any time:
.\scripts\run_docker.ps1 -ExportOnly
```

## Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) and our
[Code of Conduct](CODE_OF_CONDUCT.md) before opening an issue or pull request. To report a
security vulnerability, see [SECURITY.md](SECURITY.md).

## License

Released under the [Apache License 2.0](LICENSE).
=======
>>>>>>> 41db7e1 (feat: add first-class OpenRouter backend and update repo name to OpenDecompile)
