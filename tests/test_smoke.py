"""End-to-end smoke tests for Phase 1 (Ghidra Headless) and Phase 2 (Differential Fuzzer Oracle)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from src.compiler import compile_source_to_so
from src.config import Architecture, OptLevel, PipelineConfig, SourceLang
from src.fuzzer_oracle import ChaCha8Rng, FuzzerOracle, generate_fuzz_inputs
from src.ghidra_runner import GhidraRunner


SAMPLE_PACKET_PARSER_C = r"""
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct {
    uint16_t magic;
    uint8_t version_flags;
    uint8_t reserved;
    uint32_t sequence;
} PacketHeader;

typedef struct {
    uint32_t checksum;
    uint32_t mixed_seq;
    uint16_t payload_bytes;
    uint8_t version;
    uint8_t flags;
} PacketDigest;

static uint32_t rotl32(uint32_t value, unsigned int shift) {
    shift &= 31U;
    if (shift == 0U) {
        return value;
    }
    return (value << shift) | (value >> (32U - shift));
}

static uint32_t read_u32_le(const uint8_t *p) {
    return ((uint32_t)p[0]) |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static void write_u32_le(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFU);
    p[1] = (uint8_t)((v >> 8) & 0xFFU);
    p[2] = (uint8_t)((v >> 16) & 0xFFU);
    p[3] = (uint8_t)((v >> 24) & 0xFFU);
}

int32_t target_fn(
    const uint8_t *in_buf,
    size_t in_len,
    uint8_t *out_buf,
    size_t *out_len
) {
    if (in_buf == NULL || out_buf == NULL || out_len == NULL) {
        return -1;
    }
    if (*out_len < 12U) {
        *out_len = 0U;
        return -2;
    }
    if (in_len < 8U) {
        *out_len = 0U;
        return -3;
    }

    PacketHeader hdr;
    hdr.magic = (uint16_t)((uint16_t)in_buf[0] | ((uint16_t)in_buf[1] << 8));
    hdr.version_flags = in_buf[2];
    hdr.reserved = in_buf[3];
    hdr.sequence = read_u32_le(in_buf + 4);

    uint8_t version = (uint8_t)((hdr.version_flags >> 4) & 0x0FU);
    uint8_t flags = (uint8_t)(hdr.version_flags & 0x0FU);
    size_t payload_len = in_len - 8U;

    uint32_t acc = 0x811C9DC5U ^ ((uint32_t)hdr.magic << 16) ^ hdr.reserved;
    for (size_t i = 0U; i < payload_len; i++) {
        uint8_t b = in_buf[8U + i];
        acc ^= (uint32_t)b;
        acc *= 0x01000193U;
        acc = rotl32(acc, (unsigned int)(flags + (i & 7U)));
    }

    PacketDigest digest;
    digest.checksum = acc;
    digest.mixed_seq = rotl32(hdr.sequence ^ acc, (unsigned int)(version + 3U));
    digest.payload_bytes = (uint16_t)(payload_len & 0xFFFFU);
    digest.version = version;
    digest.flags = flags;

    write_u32_le(out_buf, digest.checksum);
    write_u32_le(out_buf + 4, digest.mixed_seq);
    out_buf[8] = (uint8_t)(digest.payload_bytes & 0xFFU);
    out_buf[9] = (uint8_t)((digest.payload_bytes >> 8) & 0xFFU);
    out_buf[10] = digest.version;
    out_buf[11] = digest.flags;
    *out_len = 12U;

    return (hdr.magic == 0xCAFEU) ? 1 : 0;
}
"""

RECONSTRUCTED_EQUIVALENT_C = r"""
#include <stddef.h>
#include <stdint.h>

static inline uint32_t rotate_left_32(uint32_t x, uint32_t r) {
    uint32_t s = r & 31U;
    return s == 0U ? x : ((x << s) | (x >> (32U - s)));
}

int32_t target_fn(
    const uint8_t *in_buf,
    size_t in_len,
    uint8_t *out_buf,
    size_t *out_len
) {
    if (!in_buf || !out_buf || !out_len) {
        return -1;
    }
    if (*out_len < 12U) {
        *out_len = 0U;
        return -2;
    }
    if (in_len < 8U) {
        *out_len = 0U;
        return -3;
    }

    uint16_t magic = (uint16_t)((uint16_t)in_buf[0] | ((uint16_t)in_buf[1] << 8));
    uint8_t vf = in_buf[2];
    uint8_t extra = in_buf[3];
    uint32_t seq = ((uint32_t)in_buf[4]) |
                   ((uint32_t)in_buf[5] << 8) |
                   ((uint32_t)in_buf[6] << 16) |
                   ((uint32_t)in_buf[7] << 24);

    uint8_t ver = (uint8_t)(vf >> 4);
    uint8_t flg = (uint8_t)(vf & 0x0FU);
    size_t body_len = in_len - 8U;

    uint32_t hash = 0x811C9DC5U ^ ((uint32_t)magic << 16) ^ (uint32_t)extra;
    for (size_t idx = 0U; idx < body_len; ++idx) {
        hash ^= (uint32_t)in_buf[8U + idx];
        hash *= 0x01000193U;
        hash = rotate_left_32(hash, (uint32_t)flg + (uint32_t)(idx & 7U));
    }

    uint32_t mixed = rotate_left_32(seq ^ hash, (uint32_t)ver + 3U);
    uint16_t len16 = (uint16_t)(body_len & 0xFFFFU);

    out_buf[0] = (uint8_t)(hash & 0xFFU);
    out_buf[1] = (uint8_t)((hash >> 8) & 0xFFU);
    out_buf[2] = (uint8_t)((hash >> 16) & 0xFFU);
    out_buf[3] = (uint8_t)((hash >> 24) & 0xFFU);
    out_buf[4] = (uint8_t)(mixed & 0xFFU);
    out_buf[5] = (uint8_t)((mixed >> 8) & 0xFFU);
    out_buf[6] = (uint8_t)((mixed >> 16) & 0xFFU);
    out_buf[7] = (uint8_t)((mixed >> 24) & 0xFFU);
    out_buf[8] = (uint8_t)(len16 & 0xFFU);
    out_buf[9] = (uint8_t)((len16 >> 8) & 0xFFU);
    out_buf[10] = ver;
    out_buf[11] = flg;
    *out_len = 12U;

    return magic == 0xCAFEU ? 1 : 0;
}
"""

# Subtle bug: off-by-one in rotation amount (ver + 2 instead of ver + 3)
RECONSTRUCTED_SUBTLE_BUG_C = RECONSTRUCTED_EQUIVALENT_C.replace(
    "(uint32_t)ver + 3U",
    "(uint32_t)ver + 2U",
)

# ASan bug: reads 1 byte past the end of in_buf on valid packets
RECONSTRUCTED_ASAN_BUG_C = RECONSTRUCTED_EQUIVALENT_C.replace(
    "for (size_t idx = 0U; idx < body_len; ++idx) {",
    "for (size_t idx = 0U; idx <= body_len; ++idx) {",
)


def _has_c_toolchain() -> bool:
    return shutil.which("clang") is not None and shutil.which("nm") is not None


def _has_ghidra() -> bool:
    return GhidraRunner(PipelineConfig()).is_available()


def test_chacha8_and_corpus_determinism() -> None:
    """Verify ChaCha8 PRNG and the 2,000-case fuzzing corpus are 100% deterministic."""
    rng_a = ChaCha8Rng(0x123456789ABCDEF0)
    rng_b = ChaCha8Rng(0x123456789ABCDEF0)
    assert rng_a.next_bytes(256) == rng_b.next_bytes(256)

    corpus_a = generate_fuzz_inputs(deterministic_count=200, random_count=1800, seed=42)
    corpus_b = generate_fuzz_inputs(deterministic_count=200, random_count=1800, seed=42)
    assert len(corpus_a) == 2000
    assert corpus_a == corpus_b
    assert b"" in corpus_a[:200]
    assert any(len(c) == 1024 for c in corpus_a[:200])


@pytest.mark.skipif(not _has_c_toolchain(), reason="Requires clang and nm (run inside Docker)")
def test_fuzzer_oracle_end_to_end(tmp_path: Path) -> None:
    """Verify differential fuzzer approves equivalent code and rejects logic & ASan bugs."""
    cfg = PipelineConfig()
    artifact = compile_source_to_so(
        SAMPLE_PACKET_PARSER_C,
        tmp_path / "build",
        source_lang=SourceLang.C,
        arch=Architecture.X86_64,
        opt_level=OptLevel.O3,
        config=cfg,
    )
    assert artifact.unstripped_so.is_file()
    assert artifact.stripped_so.is_file()
    assert artifact.entry_offset > 0

    oracle = FuzzerOracle(cfg)

    # 1. Equivalent reconstruction must pass all 2,000 tests cleanly
    ok_res = oracle.verify(
        artifact.unstripped_so,
        RECONSTRUCTED_EQUIVALENT_C,
        original_arch=Architecture.X86_64,
        reconstructed_lang=SourceLang.C,
    )
    assert ok_res.passed is True, f"Expected pass, got: {ok_res}"
    assert ok_res.tests_passed == 2000
    assert ok_res.asan_ubsan_clean is True

    # 2. Subtle logic mutation must be rejected with exact failing case info
    bug_res = oracle.verify(
        artifact.unstripped_so,
        RECONSTRUCTED_SUBTLE_BUG_C,
        original_arch=Architecture.X86_64,
        reconstructed_lang=SourceLang.C,
    )
    assert bug_res.passed is False
    assert bug_res.failing_case_index is not None
    assert bug_res.failure_reason is not None and "Output mismatch" in bug_res.failure_reason

    # 3. Out-of-bounds read must be caught by AddressSanitizer
    asan_res = oracle.verify(
        artifact.unstripped_so,
        RECONSTRUCTED_ASAN_BUG_C,
        original_arch=Architecture.X86_64,
        reconstructed_lang=SourceLang.C,
    )
    assert asan_res.passed is False
    assert asan_res.asan_ubsan_clean is False
    assert "AddressSanitizer" in asan_res.sanitizer_stderr


@pytest.mark.skipif(
    not (_has_c_toolchain() and _has_ghidra()),
    reason="Requires clang, nm, and Ghidra Headless (run inside Docker)",
)
def test_ghidra_headless_decompile_stripped_so(tmp_path: Path) -> None:
    """Compile C sample with -O3, strip all symbols, and extract pseudo-C + disasm via Ghidra."""
    cfg = PipelineConfig()
    artifact = compile_source_to_so(
        SAMPLE_PACKET_PARSER_C,
        tmp_path / "build",
        source_lang=SourceLang.C,
        arch=Architecture.X86_64,
        opt_level=OptLevel.O3,
        config=cfg,
    )

    # Confirm target_fn symbol is absent from the stripped binary's regular symbol table
    nm_proc = subprocess.run(
        ["nm", str(artifact.stripped_so)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert "target_fn" not in nm_proc.stdout

    runner = GhidraRunner(cfg)
    result = runner.decompile_function(
        artifact.stripped_so,
        artifact.entry_offset,
    )

    assert len(result.decompiled_c) > 50
    assert "{" in result.decompiled_c and "}" in result.decompiled_c
    assert len(result.disassembly) > 50
    assert "0x0000:" in result.disassembly
    assert result.elapsed_seconds >= 0.0


SAMPLE_CPP_CHECKSUM = r"""
#include <cstddef>
#include <cstdint>

namespace {
struct FrameState {
    uint32_t acc;
    uint32_t count;

    constexpr void mix(uint8_t byte) noexcept {
        acc ^= static_cast<uint32_t>(byte);
        acc *= 0x01000193U;
        acc = (acc << 7U) | (acc >> 25U);
        ++count;
    }
};
}  // namespace

extern "C" int32_t target_fn(
    const uint8_t *in_buf,
    size_t in_len,
    uint8_t *out_buf,
    size_t *out_len
) {
    if (!in_buf || !out_buf || !out_len) return -1;
    if (*out_len < 8U) { *out_len = 0U; return -2; }
    FrameState st{0x811C9DC5U, 0U};
    for (size_t i = 0; i < in_len; ++i) st.mix(in_buf[i]);
    for (size_t k = 0; k < 4U; ++k) {
        out_buf[k] = static_cast<uint8_t>((st.acc >> (k * 8U)) & 0xFFU);
        out_buf[4U + k] = static_cast<uint8_t>((st.count >> (k * 8U)) & 0xFFU);
    }
    *out_len = 8U;
    return static_cast<int32_t>(in_len & 0x7FFFFFFFU);
}
"""

SAMPLE_RUST_CHECKSUM = r"""
#[no_mangle]
pub unsafe extern "C" fn target_fn(
    in_buf: *const u8,
    in_len: usize,
    out_buf: *mut u8,
    out_len: *mut usize,
) -> i32 {
    if in_buf.is_null() || out_buf.is_null() || out_len.is_null() {
        return -1;
    }
    if *out_len < 8 {
        *out_len = 0;
        return -2;
    }
    let input = core::slice::from_raw_parts(in_buf, in_len);
    let mut acc: u32 = 0x811C_9DC5;
    for &b in input {
        acc ^= b as u32;
        acc = acc.wrapping_mul(0x0100_0193).rotate_left(7);
    }
    let out = core::slice::from_raw_parts_mut(out_buf, 8);
    out[0..4].copy_from_slice(&acc.to_le_bytes());
    out[4..8].copy_from_slice(&(in_len as u32).to_le_bytes());
    *out_len = 8;
    (in_len & 0x7FFF_FFFF) as i32
}
"""

SAMPLE_ZIG_CHECKSUM = r"""
export fn target_fn(
    in_buf: ?[*]const u8,
    in_len: usize,
    out_buf: ?[*]u8,
    out_len: ?*usize,
) i32 {
    const inp = in_buf orelse return -1;
    const outp = out_buf orelse return -1;
    const out_len_ptr = out_len orelse return -1;
    if (out_len_ptr.* < 8) {
        out_len_ptr.* = 0;
        return -2;
    }
    var acc: u32 = 0x811C9DC5;
    var i: usize = 0;
    while (i < in_len) : (i += 1) {
        acc ^= @as(u32, inp[i]);
        acc = @mulWithOverflow(acc, 0x01000193)[0];
        acc = (acc << 7) | (acc >> 25);
    }
    const cnt: u32 = @truncate(in_len);
    outp[0] = @truncate(acc);
    outp[1] = @truncate(acc >> 8);
    outp[2] = @truncate(acc >> 16);
    outp[3] = @truncate(acc >> 24);
    outp[4] = @truncate(cnt);
    outp[5] = @truncate(cnt >> 8);
    outp[6] = @truncate(cnt >> 16);
    outp[7] = @truncate(cnt >> 24);
    out_len_ptr.* = 8;
    return @intCast(in_len & 0x7FFFFFFF);
}
"""


@pytest.mark.skipif(
    shutil.which("clang++") is None or shutil.which("nm") is None,
    reason="Requires clang++ and nm (run inside Docker)",
)
def test_cpp_compile_and_fuzzer_smoke(tmp_path: Path) -> None:
    cfg = PipelineConfig()
    artifact = compile_source_to_so(
        SAMPLE_CPP_CHECKSUM,
        tmp_path / "cpp_build",
        source_lang=SourceLang.CPP,
        arch=Architecture.X86_64,
        opt_level=OptLevel.O3,
        config=cfg,
    )
    res = FuzzerOracle(cfg).verify(
        artifact.unstripped_so,
        SAMPLE_CPP_CHECKSUM,
        original_arch=Architecture.X86_64,
        reconstructed_lang=SourceLang.CPP,
        deterministic_cases=50,
        random_cases=150,
    )
    assert res.passed is True and res.asan_ubsan_clean is True


@pytest.mark.skipif(
    shutil.which("rustc") is None or shutil.which("nm") is None,
    reason="Requires rustc and nm (run inside Docker)",
)
def test_rust_compile_and_fuzzer_smoke(tmp_path: Path) -> None:
    cfg = PipelineConfig()
    artifact = compile_source_to_so(
        SAMPLE_RUST_CHECKSUM,
        tmp_path / "rust_build",
        source_lang=SourceLang.RUST,
        arch=Architecture.X86_64,
        opt_level=OptLevel.O3,
        config=cfg,
    )
    res = FuzzerOracle(cfg).verify(
        artifact.unstripped_so,
        SAMPLE_RUST_CHECKSUM,
        original_arch=Architecture.X86_64,
        reconstructed_lang=SourceLang.RUST,
        deterministic_cases=50,
        random_cases=150,
    )
    assert res.passed is True and res.asan_ubsan_clean is True


@pytest.mark.skipif(
    shutil.which("zig") is None or shutil.which("nm") is None,
    reason="Requires zig and nm (run inside Docker)",
)
def test_zig_compile_and_fuzzer_smoke(tmp_path: Path) -> None:
    cfg = PipelineConfig()
    artifact = compile_source_to_so(
        SAMPLE_ZIG_CHECKSUM,
        tmp_path / "zig_build",
        source_lang=SourceLang.ZIG,
        arch=Architecture.X86_64,
        opt_level=OptLevel.O3,
        config=cfg,
    )
    res = FuzzerOracle(cfg).verify(
        artifact.unstripped_so,
        SAMPLE_ZIG_CHECKSUM,
        original_arch=Architecture.X86_64,
        reconstructed_lang=SourceLang.ZIG,
        deterministic_cases=50,
        random_cases=150,
    )
    assert res.passed is True and res.asan_ubsan_clean is True


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
