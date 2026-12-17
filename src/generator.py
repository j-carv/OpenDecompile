"""Canonical C11/C++20/Rust/Zig source code generator across 12 diverse systems domains."""

from __future__ import annotations

import re
from enum import StrEnum
from pydantic import BaseModel, Field

from src.config import AbiKind, PipelineConfig, SourceLang
from src.llm_client import AsyncLLMClient


class Domain(StrEnum):
    """12 algorithmic & systems domains to prevent overfitting and cover real-world RE."""

    BINARY_PARSER = "binary_parser"
    DATA_STRUCTURES = "data_structures"
    CRYPTO = "crypto"
    MATH_DSP = "math_dsp"
    STATE_MACHINE = "state_machine"
    COMPRESSION = "compression"
    GRAPH_ALGORITHMS = "graph_algorithms"
    NETWORK_PROTOCOLS = "network_protocols"
    FILE_FORMATS = "file_formats"
    EMULATORS_VMS = "emulators_vms"
    OS_INTERNALS = "os_internals"
    OBFUSCATED_CONTROL_FLOW = "obfuscated_control_flow"


DOMAIN_TOPICS: dict[Domain, tuple[str, ...]] = {
    Domain.BINARY_PARSER: (
        "TLV (Type-Length-Value) nested frame parser with header validation and checksum",
        "LEB128 / ZigZag varint stream decoder with structured record summary",
        "CRC32 and Adler32 dual-checksum packet header verifier",
        "Compact binary CBOR-subset value decoder with nested map/array counters",
        "Protobuf wire-format field scanner extracting varints, fixed64, and length-delimited stats",
        "Custom telemetry frame parser with bitfields, flags, and rolling digest",
    ),
    Domain.DATA_STRUCTURES: (
        "Fixed-capacity ring buffer simulator processing push/pop/peek command stream",
        "Open-addressing Robin-Hood hash table executing insert/lookup/delete ops",
        "Static-array binary min-heap priority queue executing command batches",
        "Fixed-buffer bump/arena allocator simulating aligned alloc/free/reset commands",
        "Fixed-size doubly-linked LRU cache operating on key-value command packets",
        "Static-pool AVL/BST ordered map executing insert/search/range-sum commands",
    ),
    Domain.CRYPTO: (
        "RC4 stream cipher key scheduling and payload transform with header key",
        "ChaCha20 20-round quarter-round block mixer with nonce and counter header",
        "8-round 64-bit Feistel network block cipher with key schedule",
        "Speck64/128 lightweight block cipher in CBC-MAC authentication mode",
        "Base85 / Z85 encoder-decoder with framing header and CRC trailer",
        "SipHash-2-4 keyed message authentication tag generator",
    ),
    Domain.MATH_DSP: (
        "Q16.16 fixed-point 3D vector dot/cross product and fast integer normalization",
        "Axis-Aligned Bounding Box (AABB) vs. ray slab intersection solver",
        "Fixed-point 8-tap FIR digital signal filter with saturation clamping and peak tracking",
        "3x3 integer matrix determinant, adjugate, and modular vector transform",
        "RGB565 to YCbCr quantized color-space block converter with histogram output",
        "Fixed-point biquad IIR filter with state struct, energy accumulator, and clipping count",
    ),
    Domain.STATE_MACHINE: (
        "Deterministic finite automaton (DFA) multi-phase protocol handshake validator",
        "HDLC / SLIP sliding-window framing state machine with escape-byte unstuffing",
        "Lexical scanner state machine tokenizing identifiers, numbers, and operators",
        "Hierarchical industrial controller state machine with fault-recovery transitions",
        "UTF-8 strict byte-sequence state machine validator and codepoint classifier",
        "Rate-limiter token-bucket state machine processing timestamped event streams",
    ),
    Domain.COMPRESSION: (
        "LZSS / LZ77 sliding-window decompressor with distance/length back-references",
        "Canonical Huffman bit-stream decoder using compact code-length tables",
        "Bit-packed delta-of-delta integer timeseries codec (Gorilla-style)",
        "PackBits / RLE hybrid stream compressor-decompressor with integrity checksum",
        "Move-To-Front (MTF) transform combined with zero-run encoding",
        "Fixed-dictionary LZW-style codeword expander with bounded table reset",
    ),
    Domain.GRAPH_ALGORITHMS: (
        "Dijkstra shortest-path solver over compact static adjacency list input",
        "Kahn topological sort and cycle detector on directed graph edge stream",
        "Disjoint-Set Union (Union-Find) with path compression computing MST weight",
        "BFS connected-components and bipartiteness checker on compact graph input",
        "Grid A* / Manhattan-heuristic pathfinder on 16x16 obstacle bitmap",
        "Strongly connected components (iterative DFS / Kosaraju-style) counter on small digraph",
    ),
    Domain.NETWORK_PROTOCOLS: (
        "IPv4 + TCP header parser validating Internet Checksum, options, and flag bits",
        "DNS wire-format packet parser with pointer compression loop detection",
        "WebSocket RFC 6455 frame header parser, masking-key unwrapper, and opcode validator",
        "MQTT v3.1.1 variable-length packet header and topic filter decoder",
        "HTTP/1.1 request-line, header-key scanner, and chunked-transfer size parser",
        "QUIC-style variable-length integer frame multiplexer and ACK range decoder",
    ),
    Domain.FILE_FORMATS: (
        "ELF64 header and program-header table structural validator and summary extractor",
        "PE/COFF DOS + NT + section header parser extracting entry RVA and section flags",
        "PNG signature and IHDR/chunk length + CRC32 structural validator",
        "WAV/RIFF chunk scanner validating fmt/data subchunks and computing sample stats",
        "POSIX TAR/ustar 512-byte header octal parser and checksum verifier",
        "ZIP local file header parser validating flags, compression method, and filename bounds",
    ),
    Domain.EMULATORS_VMS: (
        "CHIP-8 16-bit opcode decoder and bounded-cycle CPU register/stack stepper",
        "Tiny RISC-V RV32I subset (ALU, shifts, branches, load/store) micro-emulator",
        "Stack-based arithmetic & conditional-jump bytecode VM with 16-slot memory",
        "Register-based 8-register micro-VM with CALL/RET frames and cycle budget",
        "Thompson NFA regex bytecode matcher supporting concat, alt, star, and char classes",
        "Forth-like postfix word interpreter with data stack and return stack",
    ),
    Domain.OS_INTERNALS: (
        "Two-level virtual-to-physical page table walker with permission/TLB-hit simulation",
        "Buddy memory allocator simulator handling split/coalesce alloc and free ops",
        "Multi-level feedback queue (MLFQ) task scheduler simulator on tick events",
        "Fixed-block slab allocator with freelist bitmap and fragmentation statistics",
        "Unix-style inode direct/indirect block-pointer resolver and bitmap allocator",
        "Lock-free SPSC ring-descriptor sequence-number wraparound simulator",
    ),
    Domain.OBFUSCATED_CONTROL_FLOW: (
        "Control-flow flattened dispatcher (switch-loop state variable) implementing CRC + TLV",
        "Table-driven indirect state transition engine with opaque arithmetic invariants",
        "Bit-sliced 4-bit S-box substitution-permutation network with mixed arithmetic",
        "MBA (Mixed Boolean-Arithmetic) equivalent integer transform pipeline with checksum",
        "Split-key XOR constant-decoded protocol validator with multi-stage state checks",
        "Encoded opcode-table finite state machine with intertwined parity verification",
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
    abi_kind: AbiKind = AbiKind.MULTI_FN_CALLGRAPH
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


def _abi_guidance(source_lang: SourceLang, abi_kind: AbiKind) -> str:
    if abi_kind == AbiKind.MULTI_FN_CALLGRAPH:
        noinline_hint = {
            SourceLang.C: "`__attribute__((noinline)) static`",
            SourceLang.CPP: "`__attribute__((noinline)) static`",
            SourceLang.RUST: "`#[inline(never)] fn`",
            SourceLang.ZIG: "`noinline fn`",
        }[source_lang]
        return (
            f"Design a REAL multi-function call graph: mark at least 3 internal helper functions "
            f"with {noinline_hint} so they are NOT inlined at -O2/-O3 and Ghidra must reconstruct "
            f"an entire multi-function module sharing structs and pointers."
        )
    return "Include at least 3 internal helper functions with rich nested struct/enum types."


class SourceGenerator:
    """Generates self-contained C11/C++20/Rust/Zig modules across 12 systems domains."""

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
        abi_kind: AbiKind = AbiKind.MULTI_FN_CALLGRAPH,
        topic: str | None = None,
        sample_index: int = 0,
        temperature: float = 0.7,
    ) -> GeneratedSample:
        """Generate a single self-contained high-complexity source sample."""
        chosen_topic = topic or self.select_topic(domain, sample_index)
        lang_labels = {
            SourceLang.C: "C (C11)",
            SourceLang.CPP: 'C++ (C++20, -fno-exceptions -fno-rtti, extern "C" target_fn)',
            SourceLang.RUST: "Rust (2021 edition, no external crates)",
            SourceLang.ZIG: "Zig (0.13, export fn target_fn)",
        }
        lang_label = lang_labels[source_lang]
        user_prompt = (
            self._prompt_template.replace("{source_lang}", lang_label)
            .replace("{domain}", domain.value)
            .replace("{topic}", chosen_topic)
            .replace("{abi_guidance}", _abi_guidance(source_lang, abi_kind))
        )

        response = await self.llm_client.complete_json(
            model=self.config.generator_model,
            system_prompt=(
                "You write bug-free, deterministic, memory-safe, non-trivial systems code in "
                "C11, C++20, Rust, and Zig. Always reply with a single valid JSON object."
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
            abi_kind=abi_kind,
            title=response.title.strip(),
            summary=response.summary.strip(),
            source_code=cleaned_code,
        )
