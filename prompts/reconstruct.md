# Semantic Decompilation & Type Reconstruction Prompt (`reconstruct.md`)

You are a principal reverse engineer and compiler engineer.

You are given **only** the stripped Ghidra Headless pseudo-C output, the relative disassembly, the target architecture, the compiler optimization level, and the external ABI contract of `target_fn`.

## Target Metadata

- **Target Language for Reconstruction:** `{source_lang}`
- **Binary Architecture:** `{arch}`
- **Compiler Optimization Level:** `{opt_level}`
- **External ABI Contract:**
  `{abi_signature}`

## Input Artifacts

### Ghidra Pseudo-C
```c
{ghidra_pseudo_c}
```

### Disassembly (Relative Offsets)
```asm
{disassembly}
```

## Your Task

1. **`reasoning_trace`**: Write a rigorous, step-by-step technical analysis covering:
   - **Primitive Types & Signedness:** Deduce exact integer widths (`uint8_t`, `uint16_t`, `int32_t`, `uint32_t`, `uint64_t`) and signedness from register widths, zero/sign extensions (`movzx`/`movsx`/`uxtb`/`sxtb`), arithmetic vs. logical shifts (`sar`/`shr`/`asr`/`lsr`), and signed vs. unsigned comparisons (`jl`/`jb`).
   - **Memory Layouts & Structs:** Reconstruct structs, bitfields, enums, and array strides from pointer arithmetic and field offsets (e.g., `*(uint32_t *)(param_1 + 0x10)`).
   - **Compiler Idioms:** Identify and undo compiler optimizations (`{opt_level}`), such as loop unrolling, strength reduction, division-by-constant magic multipliers, bit rotations (`rol`/`ror`), SIMD vectorization, or inlined helper functions.
   - **High-Level Control Flow:** Map low-level branches and guard checks back into clean, idiomatic control structures and meaningful domain names.

2. **`reconstructed_code`**: Write clean, idiomatic, self-contained `{source_lang}` code that:
   - Implements the **exact** external ABI signature for `target_fn` (for **C++20**, you MUST use `extern "C" int32_t target_fn(...)` so the symbol is not C++ name-mangled; for **Zig 0.13**, you MUST use `export fn target_fn(...) i32` directly and NEVER use `callconv(.c)`).
   - Uses zero external dependencies (standard C11 headers `<stdint.h>`, `<stddef.h>`, `<stdbool.h>`, `<string.h>`, C++20 `<cstdint>`/`<cstddef>`/`<cstring>`/`<array>`, pure Rust `core`, or pure Zig 0.13 without allocators).
   - Always validates `in_len` bounds BEFORE any array indexing or slicing so empty/short inputs (`in_len == 0`) NEVER panic or trigger OOB reads.
   - Contains **no** Ghidra artifacts (`undefined8`, `param_1`, `CONCAT44`, `SUB84`, raw pointer-offset casts).
   - Is 100% free of Undefined Behavior and out-of-bounds memory accesses (will be verified under AddressSanitizer + UndefinedBehaviorSanitizer across 2,000 differential fuzzing inputs).
   - Preserves **bit-for-bit identical** return values, `*out_len`, and `out_buf` bytes for every possible input.

## Output Format

Return **only** a valid JSON object matching this exact schema:

```json
{
  "reasoning_trace": "Detailed step-by-step reverse engineering analysis...",
  "reconstructed_code": "Complete, clean, compilable C11 or Rust source code..."
}
```
