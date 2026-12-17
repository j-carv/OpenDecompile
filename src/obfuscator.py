"""Deterministic control-flow obfuscation pass for C/C++ source modules.

Injects semantics-preserving opaque predicates and bogus unreachable control-flow
guards into ``target_fn`` so compiled binaries exercise deobfuscation reasoning
without requiring a custom LLVM fork. (Custom LLVM pass plugins can also be passed
via ``extra_c_flags``, e.g. ``-fpass-plugin=/path/to/pass.so``.)
"""

from __future__ import annotations

import hashlib
import re

_TARGET_FN_OPEN_RE = re.compile(
    r"(target_fn\s*\([^)]*\)\s*\{)",
    re.MULTILINE | re.DOTALL,
)


def obfuscate_c_source(source_code: str, *, seed_key: str = "default") -> str:
    """Inject deterministic opaque predicates and bogus branches into C/C++ ``target_fn``."""
    match = _TARGET_FN_OPEN_RE.search(source_code)
    if match is None:
        return source_code

    digest = int(hashlib.sha256(seed_key.encode()).hexdigest()[:8], 16)
    k1 = (digest & 0xFFFF) | 1
    k2 = ((digest >> 16) & 0xFFFF) | 3

    # Opaque predicate: for any integer x, (x * (x + 1)) % 2 == 0 is always true,
    # and ((x | 1) * (x | 1)) & 1 == 1 is always true, yet volatile prevents trivial folding.
    guard_snippet = (
        "\n"
        f"    volatile uint32_t _obf_s = (uint32_t)(in_len ^ {k1}u);\n"
        f"    uint32_t _obf_p = (_obf_s * (_obf_s + 1u)) & 1u;\n"
        f"    if (_obf_p != 0u) {{\n"
        f"        volatile uint32_t _obf_dead = _obf_s ^ {k2}u;\n"
        f"        if ((_obf_dead & 1u) == 2u) return -99;\n"
        f"    }}\n"
    )

    insert_at = match.end(1)
    return source_code[:insert_at] + guard_snippet + source_code[insert_at:]
