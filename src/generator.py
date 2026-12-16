"""Canonical C11/Rust source code generator across diverse algorithmic domains."""

from __future__ import annotations

import re
from enum import StrEnum
from pydantic import BaseModel, Field

from src.config import PipelineConfig, SourceLang
from src.llm_client import AsyncLLMClient


class Domain(StrEnum):
    """Algorithmic domains used to ensure dataset diversity."""

    BINARY_PARSER = "binary_parser"
    DATA_STRUCTURES = "data_structures"
    CRYPTO = "crypto"
    MATH_DSP = "math_dsp"
    STATE_MACHINE = "state_machine"


DOMAIN_TOPICS: dict[Domain, tuple[str, ...]] = {
    Domain.BINARY_PARSER: (
        "TLV (Type-Length-Value) frame parser with header validation and checksum",
        "LEB128 / ZigZag varint encoder-decoder with structured record summary",
        "CRC32 and Adler32 dual-checksum packet header verifier",
        "Compact binary DNS-like label and bitfield header decoder",
        "Run-Length Encoding (RLE) framed stream decoder with magic header",
        "Network packet header parser with bitfields, flags, and payload digest",
    ),
    Domain.DATA_STRUCTURES: (
        "Fixed-capacity ring buffer simulator processing push/pop command stream",
        "Open-addressing linear-probing hash table executing insert/lookup ops",
        "Static-array binary min-heap priority queue executing command batches",
        "Simple fixed-buffer bump/arena allocator simulating alloc/reset commands",
        "Fixed-size LRU cache tracker operating on key-value command packets",
        "Binary search tree over static node pool with traversal summary",
    ),
    Domain.CRYPTO: (
        "RC4 stream cipher key scheduling and payload encryption with header key",
        "ChaCha20 quarter-round block mixer with nonce and counter header",
        "4-round 64-bit Feistel network block cipher with key schedule",
        "Base64 / Base85 custom-alphabet encoder with checksum trailer",
        "Rolling XOR + Murmur3-style avalanche stream obfuscator",
        "SipHash-inspired keyed message authentication tag generator",
    ),
    Domain.MATH_DSP: (
        "Q16.16 fixed-point 3D vector dot/cross product and normalization",
        "Axis-Aligned Bounding Box (AABB) vs. ray slab intersection solver",
        "Fixed-point 4-tap FIR digital signal filter with saturation clamping",
        "2x2 and 3x3 integer matrix determinant and modular transformation",
        "Integer color-space RGB565 to YCbCr quantized converter",
        "Fixed-point biquad IIR filter with state struct and peak detector",
    ),
    Domain.STATE_MACHINE: (
        "Tiny stack-based bytecode VM executing arithmetic and branch opcodes",
        "Deterministic finite automaton (DFA) protocol handshake validator",
        "Sliding-window framing state machine with escape-byte unstuffing",
        "Register-based 4-register micro-interpreter with bounded cycle budget",
        "Lexical scanner state machine classifying tokens and emitting counts",
        "Hierarchical traffic/elevator controller state machine simulator",
    ),
}

_CODE_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_+-]*\s*\n(.*?)\n```\s*$", re.DOTALL)


class _GeneratorLLMResponse(BaseModel):
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    source_code: str = Field(min_length=20)


class GeneratedSample(BaseModel):
    """Canonical source sample generated prior to compilation and Ghidra analysis."""

    domain: Domain
    topic: str
    source_lang: SourceLang
    title: str
    summary: str
    source_code: str


def strip_markdown_code_fences(code: str) -> str:
    """Remove accidental markdown code fences surrounding generated source code."""
    cleaned = code.strip()
    match = _CODE_FENCE_RE.match(cleaned)
    if match:
        return match.group(1).strip() + "\n"
    return cleaned + "\n"


class SourceGenerator:
    """Generates self-contained C11 or Rust modules adhering to the target_fn ABI."""

    def __init__(
        self,
        llm_client: AsyncLLMClient,
        config: PipelineConfig | None = None,
    ) -> None:
        self.llm_client = llm_client
        self.config = config or PipelineConfig()
        prompt_path = self.config.prompts_dir / "source_gen.md"
        self._prompt_template = prompt_path.read_text(encoding="utf-8")

    @staticmethod
    def select_topic(domain: Domain, index: int) -> str:
        """Deterministically cycle through diverse topics for a given domain."""
        topics = DOMAIN_TOPICS[domain]
        return topics[index % len(topics)]

    async def generate(
        self,
        domain: Domain,
        source_lang: SourceLang,
        *,
        topic: str | None = None,
        sample_index: int = 0,
        temperature: float = 0.7,
    ) -> GeneratedSample:
        """Generate a single self-contained C11 or Rust source sample."""
        chosen_topic = topic or self.select_topic(domain, sample_index)
        lang_labels = {
            SourceLang.C: "C (C11)",
            SourceLang.CPP: "C++ (C++20, -fno-exceptions -fno-rtti, extern \"C\" target_fn)",
            SourceLang.RUST: "Rust (2021 edition, no external crates)",
            SourceLang.ZIG: "Zig (0.13, export fn target_fn)",
        }
        lang_label = lang_labels[source_lang]
        user_prompt = (
            self._prompt_template.replace("{source_lang}", lang_label)
            .replace("{domain}", domain.value)
            .replace("{topic}", chosen_topic)
        )

        response = await self.llm_client.complete_json(
            model=self.config.generator_model,
            system_prompt=(
                "You write bug-free, deterministic, memory-safe systems code in C11, C++20, Rust, and Zig. "
                "Always reply with a single valid JSON object."
            ),
            user_prompt=user_prompt,
            response_model=_GeneratorLLMResponse,
            temperature=temperature,
            reasoning_effort=self.config.generator_reasoning_effort,
        )

        cleaned_code = strip_markdown_code_fences(response.source_code)
        if "target_fn" not in cleaned_code:
            raise ValueError("Generated source code does not define 'target_fn'.")

        return GeneratedSample(
            domain=domain,
            topic=chosen_topic,
            source_lang=source_lang,
            title=response.title.strip(),
            summary=response.summary.strip(),
            source_code=cleaned_code,
        )
