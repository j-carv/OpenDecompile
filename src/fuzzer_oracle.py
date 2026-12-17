"""Differential fuzzing oracle with ASan/UBSan verification and ChaCha8 PRNG."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from src.config import Architecture, PipelineConfig, SourceLang

ASAN_EXIT_CODE = 77
UBSAN_EXIT_CODE = 78
OUTPUT_OVERFLOW_EXIT_CODE = 79


class ChaCha8Rng:
    """Deterministic pure-Python ChaCha8 PRNG for reproducible fuzzing across platforms."""

    _CONSTANTS = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)

    def __init__(self, seed: int) -> None:
        s0 = seed & 0xFFFFFFFF
        s1 = (seed >> 32) & 0xFFFFFFFF
        # Expand 64-bit seed into 8 key words using SplitMix-style mixing
        key_words: list[int] = []
        state = (seed ^ 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        for _ in range(8):
            state = (state + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
            z = state
            z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
            z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
            z = z ^ (z >> 31)
            key_words.append(z & 0xFFFFFFFF)
        self._key = tuple(key_words)
        self._nonce = (s0 ^ 0xA5A5A5A5, s1 ^ 0x5A5A5A5A)
        self._counter = 0
        self._buffer = bytearray()

    @staticmethod
    def _rotl32(val: int, shift: int) -> int:
        return ((val << shift) & 0xFFFFFFFF) | (val >> (32 - shift))

    @classmethod
    def _quarter_round(cls, st: list[int], a: int, b: int, c: int, d: int) -> None:
        st[a] = (st[a] + st[b]) & 0xFFFFFFFF
        st[d] = cls._rotl32(st[d] ^ st[a], 16)
        st[c] = (st[c] + st[d]) & 0xFFFFFFFF
        st[b] = cls._rotl32(st[b] ^ st[c], 12)
        st[a] = (st[a] + st[b]) & 0xFFFFFFFF
        st[d] = cls._rotl32(st[d] ^ st[a], 8)
        st[c] = (st[c] + st[d]) & 0xFFFFFFFF
        st[b] = cls._rotl32(st[b] ^ st[c], 7)

    def _refill(self) -> None:
        ctr_lo = self._counter & 0xFFFFFFFF
        ctr_hi = (self._counter >> 32) & 0xFFFFFFFF
        init = [
            *self._CONSTANTS,
            *self._key,
            ctr_lo,
            ctr_hi,
            self._nonce[0],
            self._nonce[1],
        ]
        work = init[:]
        # 8 rounds = 4 double rounds (column + diagonal)
        for _ in range(4):
            self._quarter_round(work, 0, 4, 8, 12)
            self._quarter_round(work, 1, 5, 9, 13)
            self._quarter_round(work, 2, 6, 10, 14)
            self._quarter_round(work, 3, 7, 11, 15)
            self._quarter_round(work, 0, 5, 10, 15)
            self._quarter_round(work, 1, 6, 11, 12)
            self._quarter_round(work, 2, 7, 8, 13)
            self._quarter_round(work, 3, 4, 9, 14)

        out = [(work[i] + init[i]) & 0xFFFFFFFF for i in range(16)]
        self._buffer.extend(struct.pack("<16I", *out))
        self._counter += 1

    def next_bytes(self, n: int) -> bytes:
        """Return n deterministic pseudo-random bytes."""
        if n <= 0:
            return b""
        while len(self._buffer) < n:
            self._refill()
        result = bytes(self._buffer[:n])
        del self._buffer[:n]
        return result

    def next_u32(self) -> int:
        """Return an unsigned 32-bit pseudo-random integer."""
        return struct.unpack("<I", self.next_bytes(4))[0]

    def randint(self, low: int, high: int) -> int:
        """Return a deterministic integer in [low, high] inclusive."""
        span = high - low + 1
        return low + (self.next_u32() % span)


def generate_deterministic_edge_cases(
    count: int = 200,
    max_len: int = 1024,
) -> list[bytes]:
    """Generate deterministic edge-case byte buffers targeting boundary & integer bugs."""
    cases: list[bytes] = []

    # 1. Empty buffer & critical lengths with constant fills
    lengths = [0, 1, 2, 3, 4, 7, 8, 15, 16, 31, 32, 63, 64, 127, 128, 255, 256, 512, 1024]
    lengths = [n for n in lengths if n <= max_len]
    fill_bytes = (0x00, 0xFF, 0x01, 0x7F, 0x80, 0xAA, 0x55)

    cases.append(b"")
    for fill in fill_bytes:
        for length in lengths[1:]:
            cases.append(bytes([fill]) * length)

    # 2. Ascending & descending ramps across key sizes
    for length in (4, 8, 16, 32, 64, 128, 256, min(512, max_len), max_len):
        cases.append(bytes(i & 0xFF for i in range(length)))
        cases.append(bytes((255 - i) & 0xFF for i in range(length)))

    # 3. Signed/unsigned integer boundary encodings (little-endian and big-endian)
    int32_vals = [0, 1, -1, 127, -128, 32767, -32768, 0x7FFFFFFF, -0x80000000]
    for v in int32_vals:
        cases.append(struct.pack("<i", v))
        cases.append(struct.pack(">i", v))
        cases.append(struct.pack("<iiii", v, v, v, v))

    int64_vals = [0, 1, -1, 0x7FFFFFFFFFFFFFFF, -0x8000000000000000]
    for v in int64_vals:
        cases.append(struct.pack("<q", v))
        cases.append(struct.pack(">q", v))
        cases.append(struct.pack("<qq", v, v))

    # 4. Walking 1-bit and walking 0-bit patterns on 8-byte words
    for bit in range(0, 64, 4):
        val = 1 << bit
        cases.append(struct.pack("<Q", val))
        cases.append(struct.pack("<Q", (~val) & 0xFFFFFFFFFFFFFFFF))

    # Deduplicate while preserving deterministic order
    unique_cases: list[bytes] = []
    seen: set[bytes] = set()
    for item in cases:
        if len(item) <= max_len and item not in seen:
            seen.add(item)
            unique_cases.append(item)
        if len(unique_cases) >= count:
            return unique_cases[:count]

    # Deterministically pad if count > generated unique patterns
    pad_rng = ChaCha8Rng(0xD37E_A110_0000_0001)
    while len(unique_cases) < count:
        size = pad_rng.randint(1, min(64, max_len))
        candidate = pad_rng.next_bytes(size)
        if candidate not in seen:
            seen.add(candidate)
            unique_cases.append(candidate)

    return unique_cases[:count]


def generate_fuzz_inputs(
    deterministic_count: int = 200,
    random_count: int = 1800,
    *,
    seed: int = 0x5EED_C0DE_2026_0001,
    max_input_bytes: int = 1024,
) -> list[bytes]:
    """Generate the full fuzzing corpus: deterministic edge cases + ChaCha8 random cases."""
    inputs = generate_deterministic_edge_cases(
        count=deterministic_count,
        max_len=max_input_bytes,
    )
    rng = ChaCha8Rng(seed)

    for i in range(random_count):
        bucket = i % 10
        if bucket < 4:
            length = rng.randint(0, min(32, max_input_bytes))
        elif bucket < 8:
            length = rng.randint(1, min(256, max_input_bytes))
        else:
            length = rng.randint(1, max_input_bytes)
        inputs.append(rng.next_bytes(length))

    return inputs


_DLOPEN_HARNESS_C = r"""
#define _POSIX_C_SOURCE 200809L
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int32_t (*target_fn_t)(
    const uint8_t *in_buf,
    size_t in_len,
    uint8_t *out_buf,
    size_t *out_len
);

static int read_exact(FILE *fp, void *buf, size_t n) {
    return n == 0 || fread(buf, 1, n, fp) == n;
}

static int write_exact(FILE *fp, const void *buf, size_t n) {
    return n == 0 || fwrite(buf, 1, n, fp) == n;
}

int main(int argc, char **argv) {
    if (argc != 5) {
        fprintf(stderr, "Usage: %s <so_path> <in_bin> <out_bin> <max_out_bytes>\n", argv[0]);
        return 2;
    }

    const char *so_path = argv[1];
    const char *in_path = argv[2];
    const char *out_path = argv[3];
    size_t max_out = (size_t)strtoull(argv[4], NULL, 10);

    void *handle = dlopen(so_path, RTLD_NOW | RTLD_LOCAL);
    if (!handle) {
        fprintf(stderr, "dlopen failed: %s\n", dlerror());
        return 3;
    }

    dlerror();
    target_fn_t target_fn = (target_fn_t)dlsym(handle, "target_fn");
    const char *sym_err = dlerror();
    if (sym_err != NULL || target_fn == NULL) {
        fprintf(stderr, "dlsym(target_fn) failed: %s\n", sym_err ? sym_err : "NULL");
        dlclose(handle);
        return 4;
    }

    FILE *fin = fopen(in_path, "rb");
    FILE *fout = fopen(out_path, "wb");
    if (!fin || !fout) {
        fprintf(stderr, "Failed to open input/output files\n");
        if (fin) fclose(fin);
        if (fout) fclose(fout);
        dlclose(handle);
        return 5;
    }

    uint32_t num_cases = 0;
    if (!read_exact(fin, &num_cases, sizeof(num_cases))) {
        fprintf(stderr, "Failed to read num_cases\n");
        fclose(fin);
        fclose(fout);
        dlclose(handle);
        return 6;
    }

    for (uint32_t idx = 0; idx < num_cases; idx++) {
        uint32_t in_len = 0;
        if (!read_exact(fin, &in_len, sizeof(in_len))) {
            fprintf(stderr, "Truncated input length at case %u\n", idx);
            fclose(fin);
            fclose(fout);
            dlclose(handle);
            return 7;
        }

        uint8_t *in_buf = (uint8_t *)malloc(in_len > 0 ? in_len : 1);
        uint8_t *out_buf = (uint8_t *)malloc(max_out > 0 ? max_out : 1);
        if (!in_buf || !out_buf) {
            fprintf(stderr, "Out of memory at case %u\n", idx);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            dlclose(handle);
            return 8;
        }

        if (in_len > 0 && !read_exact(fin, in_buf, in_len)) {
            fprintf(stderr, "Truncated input payload at case %u\n", idx);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            dlclose(handle);
            return 9;
        }

        memset(out_buf, 0xCD, max_out);
        size_t out_len = max_out;
        int32_t ret = target_fn(in_buf, (size_t)in_len, out_buf, &out_len);

        if (out_len > max_out) {
            fprintf(stderr, "Case %u: out_len (%zu) exceeded max_out (%zu)\n", idx, out_len, max_out);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            dlclose(handle);
            return 79;
        }

        uint32_t out_len_u32 = (uint32_t)out_len;
        if (!write_exact(fout, &idx, sizeof(idx)) ||
            !write_exact(fout, &ret, sizeof(ret)) ||
            !write_exact(fout, &out_len_u32, sizeof(out_len_u32)) ||
            !write_exact(fout, out_buf, out_len)) {
            fprintf(stderr, "Failed writing output at case %u\n", idx);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            dlclose(handle);
            return 10;
        }

        free(in_buf);
        free(out_buf);
    }

    fclose(fin);
    fclose(fout);
    dlclose(handle);
    return 0;
}
"""

_DIRECT_SANITIZED_HARNESS_C = r"""
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int32_t target_fn(
    const uint8_t *in_buf,
    size_t in_len,
    uint8_t *out_buf,
    size_t *out_len
);

static int read_exact(FILE *fp, void *buf, size_t n) {
    return n == 0 || fread(buf, 1, n, fp) == n;
}

static int write_exact(FILE *fp, const void *buf, size_t n) {
    return n == 0 || fwrite(buf, 1, n, fp) == n;
}

int main(int argc, char **argv) {
    if (argc != 4) {
        fprintf(stderr, "Usage: %s <in_bin> <out_bin> <max_out_bytes>\n", argv[0]);
        return 2;
    }

    const char *in_path = argv[1];
    const char *out_path = argv[2];
    size_t max_out = (size_t)strtoull(argv[3], NULL, 10);

    FILE *fin = fopen(in_path, "rb");
    FILE *fout = fopen(out_path, "wb");
    if (!fin || !fout) {
        fprintf(stderr, "Failed to open input/output files\n");
        if (fin) fclose(fin);
        if (fout) fclose(fout);
        return 5;
    }

    uint32_t num_cases = 0;
    if (!read_exact(fin, &num_cases, sizeof(num_cases))) {
        fprintf(stderr, "Failed to read num_cases\n");
        fclose(fin);
        fclose(fout);
        return 6;
    }

    for (uint32_t idx = 0; idx < num_cases; idx++) {
        uint32_t in_len = 0;
        if (!read_exact(fin, &in_len, sizeof(in_len))) {
            fprintf(stderr, "Truncated input length at case %u\n", idx);
            fclose(fin);
            fclose(fout);
            return 7;
        }

        /* Exact-sized heap allocation lets ASan catch 1-byte OOB reads */
        uint8_t *in_buf = (uint8_t *)malloc(in_len > 0 ? in_len : 1);
        uint8_t *out_buf = (uint8_t *)malloc(max_out > 0 ? max_out : 1);
        if (!in_buf || !out_buf) {
            fprintf(stderr, "Out of memory at case %u\n", idx);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            return 8;
        }

        if (in_len > 0 && !read_exact(fin, in_buf, in_len)) {
            fprintf(stderr, "Truncated input payload at case %u\n", idx);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            return 9;
        }

        memset(out_buf, 0xCD, max_out);
        size_t out_len = max_out;
        int32_t ret = target_fn(in_buf, (size_t)in_len, out_buf, &out_len);

        if (out_len > max_out) {
            fprintf(stderr, "Case %u: out_len (%zu) exceeded max_out (%zu)\n", idx, out_len, max_out);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            return 79;
        }

        uint32_t out_len_u32 = (uint32_t)out_len;
        if (!write_exact(fout, &idx, sizeof(idx)) ||
            !write_exact(fout, &ret, sizeof(ret)) ||
            !write_exact(fout, &out_len_u32, sizeof(out_len_u32)) ||
            !write_exact(fout, out_buf, out_len)) {
            fprintf(stderr, "Failed writing output at case %u\n", idx);
            free(in_buf);
            free(out_buf);
            fclose(fin);
            fclose(fout);
            return 10;
        }

        free(in_buf);
        free(out_buf);
    }

    fclose(fin);
    fclose(fout);
    return 0;
}
"""


@dataclass(slots=True)
class CaseOutput:
    """Single test case execution result."""

    case_index: int
    return_value: int
    output_bytes: bytes


class FuzzResult(BaseModel):
    """Structured result of differential fuzzing between original binary and reconstructed source."""

    passed: bool
    total_tests: int
    tests_passed: int
    asan_ubsan_clean: bool
    failure_reason: str | None = None
    failing_case_index: int | None = None
    failing_input_hex: str | None = None
    expected_return: int | None = None
    actual_return: int | None = None
    expected_output_hex: str | None = None
    actual_output_hex: str | None = None
    sanitizer_stderr: str = ""
    elapsed_seconds: float = Field(ge=0.0)


def _write_input_batch(path: Path, inputs: list[bytes]) -> None:
    with path.open("wb") as handle:
        handle.write(struct.pack("<I", len(inputs)))
        for payload in inputs:
            handle.write(struct.pack("<I", len(payload)))
            if payload:
                handle.write(payload)


def _read_output_batch(path: Path, expected_cases: int) -> list[CaseOutput]:
    results: list[CaseOutput] = []
    if not path.is_file():
        return results

    with path.open("rb") as handle:
        for _ in range(expected_cases):
            header = handle.read(12)
            if len(header) < 12:
                break
            idx, ret_val, out_len = struct.unpack("<IiI", header)
            out_bytes = handle.read(out_len)
            if len(out_bytes) < out_len:
                break
            results.append(CaseOutput(case_index=idx, return_value=ret_val, output_bytes=out_bytes))
    return results


def _has_sanitizer_error(returncode: int, stderr: str) -> bool:
    if returncode in (ASAN_EXIT_CODE, UBSAN_EXIT_CODE, OUTPUT_OVERFLOW_EXIT_CODE):
        return True
    if returncode < 0 or returncode > 128:
        return True
    markers = (
        "AddressSanitizer",
        "UndefinedBehaviorSanitizer",
        "runtime error:",
        "ERROR: LeakSanitizer",
        "SUMMARY: AddressSanitizer",
        "SUMMARY: UndefinedBehaviorSanitizer",
    )
    return any(marker in stderr for marker in markers)


def _hex_preview(data: bytes, limit: int = 64) -> str:
    if len(data) <= limit:
        return data.hex()
    return f"{data[:limit].hex()}...({len(data)} bytes)"


class FuzzerOracle:
    """Differential testing oracle comparing original .so against reconstructed C/Rust code."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self.config = config or PipelineConfig()

    def _compile_dlopen_harness(self, work_dir: Path, arch: Architecture) -> Path:
        harness_src = work_dir / f"dlopen_harness_{arch.value}.c"
        harness_bin = work_dir / f"dlopen_harness_{arch.value}"
        harness_src.write_text(_DLOPEN_HARNESS_C, encoding="utf-8")

        compiler = (
            self.config.c_compiler_x86_64
            if arch == Architecture.X86_64
            else self.config.c_compiler_aarch64
        )
        cmd = [compiler, "-std=c11", "-O2", str(harness_src), "-ldl", "-o", str(harness_bin)]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.config.compile_timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to compile dlopen harness ({arch.value}):\n{proc.stderr}")
        return harness_bin

    def _compile_reconstructed_c_sanitized(
        self,
        work_dir: Path,
        reconstructed_code: str,
    ) -> tuple[Path | None, str]:
        recon_src = work_dir / "reconstructed.c"
        harness_src = work_dir / "sanitized_harness.c"
        harness_bin = work_dir / "reconstructed_asan_harness"

        recon_src.write_text(reconstructed_code, encoding="utf-8")
        harness_src.write_text(_DIRECT_SANITIZED_HARNESS_C, encoding="utf-8")

        cmd = [
            self.config.c_compiler_x86_64,
            "-std=c11",
            "-O1",
            "-g",
            "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            "-Wall",
            "-Wextra",
            str(harness_src),
            str(recon_src),
            "-o",
            str(harness_bin),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.config.compile_timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            return None, proc.stderr or proc.stdout
        return harness_bin, proc.stderr

    def _compile_reconstructed_cpp_sanitized(
        self,
        work_dir: Path,
        reconstructed_code: str,
    ) -> tuple[Path | None, str]:
        recon_src = work_dir / "reconstructed.cpp"
        harness_src = work_dir / "sanitized_harness.c"
        harness_obj = work_dir / "sanitized_harness.o"
        recon_obj = work_dir / "reconstructed.o"
        harness_bin = work_dir / "reconstructed_cpp_asan_harness"

        recon_src.write_text(reconstructed_code, encoding="utf-8")
        harness_src.write_text(_DIRECT_SANITIZED_HARNESS_C, encoding="utf-8")

        c_cmd = [
            self.config.c_compiler_x86_64,
            "-std=c11",
            "-O1",
            "-g",
            "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            "-c",
            str(harness_src),
            "-o",
            str(harness_obj),
        ]
        p1 = subprocess.run(
            c_cmd,
            capture_output=True,
            text=True,
            timeout=self.config.compile_timeout_seconds,
            check=False,
        )
        if p1.returncode != 0:
            return None, p1.stderr or p1.stdout

        cpp_cmd = [
            self.config.cpp_compiler_x86_64,
            "-std=c++20",
            "-O1",
            "-g",
            "-fno-exceptions",
            "-fno-rtti",
            "-fno-omit-frame-pointer",
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            "-Wall",
            "-Wextra",
            "-c",
            str(recon_src),
            "-o",
            str(recon_obj),
        ]
        p2 = subprocess.run(
            cpp_cmd,
            capture_output=True,
            text=True,
            timeout=self.config.compile_timeout_seconds,
            check=False,
        )
        if p2.returncode != 0:
            return None, p2.stderr or p2.stdout

        link_cmd = [
            self.config.cpp_compiler_x86_64,
            "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all",
            str(harness_obj),
            str(recon_obj),
            "-o",
            str(harness_bin),
        ]
        p3 = subprocess.run(
            link_cmd,
            capture_output=True,
            text=True,
            timeout=self.config.compile_timeout_seconds,
            check=False,
        )
        if p3.returncode != 0:
            return None, p3.stderr or p3.stdout
        return harness_bin, p2.stderr

    def _compile_reconstructed_zig(
        self,
        work_dir: Path,
        reconstructed_code: str,
    ) -> tuple[Path | None, str]:
        recon_src = work_dir / "reconstructed.zig"
        recon_so = work_dir / "reconstructed_zig.so"
        recon_src.write_text(reconstructed_code, encoding="utf-8")

        cmd = [
            self.config.zig_compiler,
            "build-lib",
            "-dynamic",
            "-fPIC",
            "-O",
            "Debug",
            f"-femit-bin={recon_so}",
            str(recon_src),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.config.compile_timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            return None, proc.stderr or proc.stdout
        return recon_so, proc.stderr

    def _compile_reconstructed_rust(
        self,
        work_dir: Path,
        reconstructed_code: str,
    ) -> tuple[Path | None, str]:
        recon_src = work_dir / "reconstructed.rs"
        recon_so = work_dir / "reconstructed.so"
        recon_src.write_text(reconstructed_code, encoding="utf-8")

        cmd = [
            self.config.rust_compiler,
            "--edition=2021",
            "--crate-type=cdylib",
            "-C",
            "opt-level=1",
            "-C",
            "debug-assertions=on",
            "-C",
            "overflow-checks=on",
            str(recon_src),
            "-o",
            str(recon_so),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.config.compile_timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            return None, proc.stderr or proc.stdout
        return recon_so, proc.stderr

    def _run_harness_subprocess(
        self,
        cmd: list[str],
        *,
        with_sanitizers: bool,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        if with_sanitizers:
            env["ASAN_OPTIONS"] = (
                f"detect_leaks=0:halt_on_error=1:exitcode={ASAN_EXIT_CODE}:abort_on_error=0"
            )
            env["UBSAN_OPTIONS"] = f"print_stacktrace=1:halt_on_error=1:exitcode={UBSAN_EXIT_CODE}"

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=self.config.fuzz_batch_timeout_seconds)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(Exception):
                proc.communicate(timeout=5)
            raise
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
        )

    def verify(
        self,
        original_so: Path,
        reconstructed_code: str,
        *,
        original_arch: Architecture = Architecture.X86_64,
        reconstructed_lang: SourceLang = SourceLang.C,
        deterministic_cases: int | None = None,
        random_cases: int | None = None,
        seed: int | None = None,
    ) -> FuzzResult:
        """Compile reconstructed code with ASan/UBSan and fuzz-compare against original .so."""
        start_time = time.monotonic()
        original_so = original_so.resolve()

        det_count = (
            self.config.fuzz_deterministic_cases
            if deterministic_cases is None
            else deterministic_cases
        )
        rand_count = self.config.fuzz_random_cases if random_cases is None else random_cases
        total_tests = det_count + rand_count
        fuzz_seed = self.config.fuzz_seed if seed is None else seed

        if not original_so.is_file():
            return FuzzResult(
                passed=False,
                total_tests=total_tests,
                tests_passed=0,
                asan_ubsan_clean=False,
                failure_reason=f"Original shared library not found: {original_so}",
                elapsed_seconds=round(time.monotonic() - start_time, 3),
            )

        inputs = generate_fuzz_inputs(
            deterministic_count=det_count,
            random_count=rand_count,
            seed=fuzz_seed,
            max_input_bytes=self.config.fuzz_max_input_bytes,
        )

        with tempfile.TemporaryDirectory(prefix="ghidra_fuzz_") as tmp_dir_str:
            work_dir = Path(tmp_dir_str)
            in_batch = work_dir / "inputs.bin"
            orig_out_batch = work_dir / "orig_outputs.bin"
            recon_out_batch = work_dir / "recon_outputs.bin"
            _write_input_batch(in_batch, inputs)

            # 1. Compile and execute original .so harness
            orig_harness = self._compile_dlopen_harness(work_dir, original_arch)
            orig_cmd: list[str] = []
            if original_arch == Architecture.AARCH64:
                qemu = shutil.which(self.config.qemu_aarch64_bin) or self.config.qemu_aarch64_bin
                orig_cmd.extend([qemu, "-L", str(self.config.aarch64_sysroot)])
            orig_cmd.extend(
                [
                    str(orig_harness),
                    str(original_so),
                    str(in_batch),
                    str(orig_out_batch),
                    str(self.config.fuzz_max_output_bytes),
                ]
            )

            try:
                orig_proc = self._run_harness_subprocess(orig_cmd, with_sanitizers=False)
            except subprocess.TimeoutExpired:
                return FuzzResult(
                    passed=False,
                    total_tests=total_tests,
                    tests_passed=0,
                    asan_ubsan_clean=True,
                    failure_reason="Original binary timed out during fuzzing batch.",
                    elapsed_seconds=round(time.monotonic() - start_time, 3),
                )

            if orig_proc.returncode != 0:
                return FuzzResult(
                    passed=False,
                    total_tests=total_tests,
                    tests_passed=0,
                    asan_ubsan_clean=True,
                    failure_reason=(
                        f"Original binary harness failed (exit {orig_proc.returncode}): "
                        f"{orig_proc.stderr.strip()}"
                    ),
                    elapsed_seconds=round(time.monotonic() - start_time, 3),
                )

            orig_outputs = _read_output_batch(orig_out_batch, total_tests)
            if len(orig_outputs) != total_tests:
                return FuzzResult(
                    passed=False,
                    total_tests=total_tests,
                    tests_passed=0,
                    asan_ubsan_clean=True,
                    failure_reason=(
                        f"Original harness produced {len(orig_outputs)}/{total_tests} outputs."
                    ),
                    elapsed_seconds=round(time.monotonic() - start_time, 3),
                )

            # 2. Compile and execute reconstructed code (ASan+UBSan for C/C++, safety checks for Rust/Zig)
            if reconstructed_lang in (SourceLang.C, SourceLang.CPP):
                compiler_fn = (
                    self._compile_reconstructed_c_sanitized
                    if reconstructed_lang == SourceLang.C
                    else self._compile_reconstructed_cpp_sanitized
                )
                recon_bin, compile_err = compiler_fn(work_dir, reconstructed_code)
                if recon_bin is None:
                    return FuzzResult(
                        passed=False,
                        total_tests=total_tests,
                        tests_passed=0,
                        asan_ubsan_clean=False,
                        failure_reason=(
                            f"Reconstructed {reconstructed_lang.value.upper()} failed to compile:\n"
                            f"{compile_err.strip()}"
                        ),
                        sanitizer_stderr=compile_err.strip(),
                        elapsed_seconds=round(time.monotonic() - start_time, 3),
                    )
                recon_cmd = [
                    str(recon_bin),
                    str(in_batch),
                    str(recon_out_batch),
                    str(self.config.fuzz_max_output_bytes),
                ]
                use_sanitizers = True
            else:
                compile_so_fn = (
                    self._compile_reconstructed_rust
                    if reconstructed_lang == SourceLang.RUST
                    else self._compile_reconstructed_zig
                )
                recon_so, compile_err = compile_so_fn(work_dir, reconstructed_code)
                if recon_so is None:
                    return FuzzResult(
                        passed=False,
                        total_tests=total_tests,
                        tests_passed=0,
                        asan_ubsan_clean=False,
                        failure_reason=(
                            f"Reconstructed {reconstructed_lang.value} failed to compile:\n"
                            f"{compile_err.strip()}"
                        ),
                        sanitizer_stderr=compile_err.strip(),
                        elapsed_seconds=round(time.monotonic() - start_time, 3),
                    )
                host_harness = (
                    orig_harness
                    if original_arch == Architecture.X86_64
                    else self._compile_dlopen_harness(work_dir, Architecture.X86_64)
                )
                recon_cmd = [
                    str(host_harness),
                    str(recon_so),
                    str(in_batch),
                    str(recon_out_batch),
                    str(self.config.fuzz_max_output_bytes),
                ]
                use_sanitizers = False

            try:
                recon_proc = self._run_harness_subprocess(recon_cmd, with_sanitizers=use_sanitizers)
            except subprocess.TimeoutExpired:
                return FuzzResult(
                    passed=False,
                    total_tests=total_tests,
                    tests_passed=0,
                    asan_ubsan_clean=False,
                    failure_reason="Reconstructed binary timed out (possible infinite loop).",
                    elapsed_seconds=round(time.monotonic() - start_time, 3),
                )

            sanitizer_triggered = _has_sanitizer_error(recon_proc.returncode, recon_proc.stderr)
            recon_outputs = _read_output_batch(recon_out_batch, total_tests)

            if recon_proc.returncode != 0 or sanitizer_triggered:
                failed_idx = len(recon_outputs)
                failing_input = (
                    _hex_preview(inputs[failed_idx]) if failed_idx < len(inputs) else None
                )
                return FuzzResult(
                    passed=False,
                    total_tests=total_tests,
                    tests_passed=failed_idx,
                    asan_ubsan_clean=not sanitizer_triggered,
                    failure_reason=(
                        f"Reconstructed code crashed or triggered sanitizer "
                        f"(exit {recon_proc.returncode}) at case #{failed_idx}."
                    ),
                    failing_case_index=failed_idx if failed_idx < len(inputs) else None,
                    failing_input_hex=failing_input,
                    sanitizer_stderr=recon_proc.stderr.strip(),
                    elapsed_seconds=round(time.monotonic() - start_time, 3),
                )

            if len(recon_outputs) != total_tests:
                return FuzzResult(
                    passed=False,
                    total_tests=total_tests,
                    tests_passed=len(recon_outputs),
                    asan_ubsan_clean=False,
                    failure_reason=(
                        f"Reconstructed harness produced {len(recon_outputs)}/{total_tests} cases."
                    ),
                    sanitizer_stderr=recon_proc.stderr.strip(),
                    elapsed_seconds=round(time.monotonic() - start_time, 3),
                )

            # 3. Bit-for-bit comparison of return value, output length, and output bytes
            for idx, (orig, recon) in enumerate(zip(orig_outputs, recon_outputs, strict=True)):
                if (
                    orig.return_value != recon.return_value
                    or orig.output_bytes != recon.output_bytes
                ):
                    return FuzzResult(
                        passed=False,
                        total_tests=total_tests,
                        tests_passed=idx,
                        asan_ubsan_clean=True,
                        failure_reason=(
                            f"Output mismatch at case #{idx}: "
                            f"ret expected={orig.return_value} actual={recon.return_value}, "
                            f"len expected={len(orig.output_bytes)} "
                            f"actual={len(recon.output_bytes)}"
                        ),
                        failing_case_index=idx,
                        failing_input_hex=_hex_preview(inputs[idx]),
                        expected_return=orig.return_value,
                        actual_return=recon.return_value,
                        expected_output_hex=_hex_preview(orig.output_bytes),
                        actual_output_hex=_hex_preview(recon.output_bytes),
                        sanitizer_stderr=recon_proc.stderr.strip(),
                        elapsed_seconds=round(time.monotonic() - start_time, 3),
                    )

            return FuzzResult(
                passed=True,
                total_tests=total_tests,
                tests_passed=total_tests,
                asan_ubsan_clean=True,
                sanitizer_stderr=recon_proc.stderr.strip(),
                elapsed_seconds=round(time.monotonic() - start_time, 3),
            )
