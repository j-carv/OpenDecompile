---
license: apache-2.0
language:
  - en
  - code
task_categories:
  - text-generation
tags:
  - reverse-engineering
  - decompilation
  - ghidra
  - assembly
  - disassembly
  - c
  - cpp
  - rust
  - zig
  - binary-analysis
  - fuzzing-verified
  - reasoning
size_categories:
  - 1K<n<10K
configs:
  - config_name: default
    data_files:
      - split: train
        path: data/train-*.parquet
      - split: test
        path: data/test-*.parquet
---

<p align="center">
  <img src="https://raw.githubusercontent.com/j-carv/OpenDecompile-Reasoning/main/assets/logo.png" alt="OpenDecompile-Reasoning logo" width="120">
</p>

# OpenDecompile-Reasoning

> **Empirical Verification Guarantee:** Zero samples in this dataset are unverified LLM outputs. Every single row was compiled from self-contained, multi-function **C11, C++20, Rust 2021, or Zig 0.13** source code using **GCC, Clang, rustc, and Zig** across `x86_64` and `aarch64` (`-O0`, `-O1`, `-Os`, `-O2`, `-O3`), stripped of all symbols (`strip --strip-all`), decompiled via **Ghidra Headless 11.2.1**, filtered through an anti-triviality complexity gate, paired with a detailed step-by-step **`reasoning_trace`** (avg **3,085 chars/sample**), and **empirically verified for bit-for-bit functional equivalence** across **2,000 differential fuzzing inputs** under **AddressSanitizer + UndefinedBehaviorSanitizer** (and Rust/Zig runtime safety checks).

---

## Real Side-by-Side Example (from `train` split)

**Metadata:** `domain: crypto` | `source_lang: c` | `arch: x86_64` | `opt_level: -O3` | `disasm_instructions: 38` | `branch_count: 12` | `fuzz_tests_passed: 2000` | `asan_ubsan_clean: true`

### Input (`ghidra_pseudo_c` — stripped `-O3` binary)

```c
// Function: target_fn @ 0x101100
int target_fn(char *param_1, ulong param_2, long param_3, undefined8 *param_4)
{
  ulong uVar1;
  ushort uVar2;
  int iVar3;

  iVar3 = -1;
  if ((((((param_4 != (undefined8 *)0x0) && (*param_4 = 0, param_1 != (char *)0x0)) &&
        (param_3 != 0)) &&
       ((iVar3 = -3, 0xfffffffffffffbfa < param_2 - 0x40b && (uVar1 = param_2 - 4, 3 < uVar1)))) &&
      ((*param_1 == 'R' && ((param_1[1] == 'X' && (param_1[2] == '\x01')))))) &&
     ((5 < uVar1 && ((byte)param_1[3] < 2)))) {
    uVar2 = *(ushort *)(param_1 + 4);
    if ((uVar2 < 0x401) && (uVar1 == (ulong)uVar2 + 6)) {
      iVar3 = ((ushort)(uVar2 + 10) == param_2) - 3;
    }
  }
  return iVar3;
}
```

### Verified Output (`reconstructed_code` — 2,000/2,000 fuzz tests passed, ASan/UBSan clean)

```c
#include <stddef.h>
#include <stdint.h>

int32_t target_fn(const uint8_t *in_buf, size_t in_len,
                  uint8_t *out_buf, size_t *out_len)
{
    if (out_len == NULL) {
        return -1;
    }
    *out_len = 0;

    if (in_buf == NULL || out_buf == NULL) {
        return -1;
    }

    if (in_len < 0x40b || in_len > 0x40b) {
        return -3;
    }

    if (in_len < 9 ||
        in_buf[0] != (uint8_t)'R' ||
        in_buf[1] != (uint8_t)'X' ||
        in_buf[2] != 1 ||
        in_buf[3] > 1) {
        return -3;
    }

    uint16_t payload_len = (uint16_t)((uint16_t)in_buf[4] |
                                      ((uint16_t)in_buf[5] << 8));
    if (payload_len > 0x400) {
        return -3;
    }

    if (in_len - 4 != (size_t)payload_len + 6) {
        return -3;
    }

    if ((uint16_t)(payload_len + 10u) != in_len) {
        return -3;
    }

    return 0;
}
```

---

## Dataset Schema (v2 — 19 Columns)

| Column | Type | Description |
| :--- | :--- | :--- |
| `id` | `string` | Unique SHA-256 hash of `ghidra_pseudo_c` + `arch` + `opt_level` + `compiler` |
| `source_group_id` | `string` | Unique algorithm group ID (guarantees **zero train/test leakage** across compiler/arch/opt variants) |
| `domain` | `string` | One of 12 systems domains (`binary_parser`, `compression`, `crypto`, `data_structures`, `emulators_vms`, `file_formats`, `graph_algorithms`, `math_dsp`, `network_protocols`, `obfuscated_control_flow`, `os_internals`, `state_machine`) |
| `source_lang` | `string` | Target reconstruction language (`c`, `cpp`, `rust`, or `zig`) |
| `compiler` | `string` | Compiler toolchain used (`gcc`, `clang`, `rustc`, or `zig`) |
| `arch` | `string` | Binary ISA (`x86_64` or `aarch64`) |
| `opt_level` | `string` | Compiler optimization level (`-O0`, `-O1`, `-Os`, `-O2`, or `-O3`) |
| `abi_kind` | `string` | ABI contract family (`multi_fn_callgraph` with `noinline` helpers) |
| `num_functions` | `int32` | Number of functions in the Ghidra-extracted call graph (avg **7.36**) |
| `ghidra_pseudo_c` | `string` | Raw Ghidra Headless decompiler output from stripped `.so` |
| `disassembly` | `string` | Relative-offset disassembly of `target_fn` and internal callees |
| `reasoning_trace` | `string` | Step-by-step deduction of primitive types, signedness, struct layouts, compiler idioms, and control flow |
| `reconstructed_code` | `string` | Clean, typed, ASan/UBSan-verified reconstructed source code |
| `original_code` | `string` | Ground-truth canonical source code compiled into the binary |
| `fuzz_tests_passed` | `int32` | Differential fuzzing inputs verified bit-for-bit (`2000`) |
| `asan_ubsan_clean` | `bool` | Always `true` (0 sanitizer findings, 0 crashes) |
| `disasm_instructions` | `int32` | Machine instruction count extracted by Ghidra |
| `branch_count` | `int32` | Conditional/branch instruction count (control-flow complexity) |
| `difficulty` | `string` | Complexity tier (`medium` or `hard`; trivial samples are rejected) |

---

## Quickstart & SFT / GRPO Formatting

### Loading with `datasets`

```python
from datasets import load_dataset

ds = load_dataset("FL4KWasTaken/OpenDecompile-Reasoning")
print(ds)
sample = ds["train"][0]
print(sample["arch"], sample["opt_level"], sample["source_lang"], sample["difficulty"])
```

### Formatting for SFT / GRPO (`<think>` Reasoning Format)

```python
def format_for_sft(example: dict) -> dict:
    prompt = (
        f"Architecture: {example['arch']} | Optimization: {example['opt_level']} | "
        f"Target Language: {example['source_lang']}\n\n"
        f"### Ghidra Pseudo-C\n```c\n{example['ghidra_pseudo_c']}\n```\n\n"
        f"### Disassembly\n```asm\n{example['disassembly']}\n```"
    )
    completion = (
        f"<think>\n{example['reasoning_trace']}\n</think>\n"
        f"```{example['source_lang']}\n{example['reconstructed_code']}\n```"
    )
    return {"prompt": prompt, "completion": completion}


sft_train = ds["train"].map(format_for_sft)
```

---

<!-- STATS:START -->
## Quality Metrics & Distribution (v2 Verified Release: `1,935` Samples)

- **Splits:** `train = 1,617` (83.6%, `9.67 MB`) | `test = 318` (16.4%, `2.02 MB`) — grouped by `source_group_id` (**240 unique algorithm groups**, **0 duplicates**, **0 train/test leakage**)
- **Call Graph Depth:** avg **7.36 functions per sample** (`noinline` helpers — enables multi-function module decompilation)
- **Verification Oracle:** 200 deterministic edge cases + 1,800 ChaCha8 pseudo-random inputs = **2,000 bit-for-bit verified tests per row** + `-fsanitize=address,undefined`
- **Difficulty Tier:** `hard`: **1,911 (98.8%)** | `medium`: **24 (1.2%)**
- **Reasoning Trace Depth:** 100% populated — **min 1,429 chars · avg 3,085 chars · max 5,971 chars** per sample

| Dimension | Distribution |
| :--- | :--- |
| **Compilers** | `gcc`: **1,132** (58.5%) · `clang`: **522** (27.0%) · `rustc`: **144** (7.4%) · `zig`: **137** (7.1%) |
| **Languages** | `c`: **897** (46.4%) · `cpp`: **757** (39.1%) · `rust`: **144** (7.4%) · `zig`: **137** (7.1%) |
| **Architectures** | `x86_64`: **1,237** (63.9%) · `aarch64`: **698** (36.1%) |
| **Optimization Levels** | `-O0`: **443** · `-O1`: **386** · `-O2`: **376** · `-O3`: **371** · `-Os`: **359** |
| **Domains (12/12)** | `compression`: **238** · `data_structures`: **225** · `graph_algorithms`: **222** · `binary_parser`: **205** · `math_dsp`: **202** · `os_internals`: **190** · `obfuscated_control_flow`: **145** · `emulators_vms`: **126** · `crypto`: **113** · `network_protocols`: **100** · `file_formats`: **85** · `state_machine`: **84** |
<!-- STATS:END -->

---

## Known Limitations

- **Empirical vs. formal equivalence:** 2,000 differential fuzzing inputs + ASan/UBSan provide strong empirical verification and catch subtle logic/memory bugs, though they do not constitute a formal mathematical (SMT) equivalence proof over all possible inputs.
- **Self-contained ABI scope:** Samples implement deterministic, sandboxed multi-function modules adhering to `target_fn(in_buf, in_len, out_buf, out_len)` rather than full multi-binary applications with live OS syscalls or networking. (Pure synthetic generation is an intentional design choice to guarantee **0% contamination** with public open-source codebases and a clean Apache-2.0 license.)
- **No commercial packers:** Binaries are stripped (`strip --strip-all`) and include an `obfuscated_control_flow` domain, while commercial anti-tamper/VM packers (e.g., VMProtect, Themida) remain out of scope.
- **Iterative growth:** This dataset is actively expanding via the open, resumable [`OpenDecompile`](https://github.com/j-carv/OpenDecompile) pipeline toward 20,000+ verified samples.
