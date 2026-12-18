"""Semantic decompilation reconstructor producing reasoning traces and clean source code."""

from __future__ import annotations

from pydantic import BaseModel, Field

from src.config import Architecture, OptLevel, PipelineConfig, SourceLang
from src.generator import strip_markdown_code_fences
from src.ghidra_runner import DecompilationResult
from src.llm_client import AsyncLLMClient

C_ABI_SIGNATURE = (
    "int32_t target_fn(const uint8_t *in_buf, size_t in_len, uint8_t *out_buf, size_t *out_len);"
)
CPP_ABI_SIGNATURE = (
    'extern "C" int32_t target_fn(const uint8_t *in_buf, size_t in_len, '
    "uint8_t *out_buf, size_t *out_len);"
)
RUST_ABI_SIGNATURE = (
    '#[no_mangle] pub unsafe extern "C" fn target_fn('
    "in_buf: *const u8, in_len: usize, out_buf: *mut u8, out_len: *mut usize) -> i32"
)
ZIG_ABI_SIGNATURE = (
    "export fn target_fn(in_buf: ?[*]const u8, in_len: usize, "
    "out_buf: ?[*]u8, out_len: ?*usize) i32"
)

_ABI_MAP = {
    SourceLang.C: (C_ABI_SIGNATURE, "C11"),
    SourceLang.CPP: (CPP_ABI_SIGNATURE, "C++20"),
    SourceLang.RUST: (RUST_ABI_SIGNATURE, "Rust"),
    SourceLang.ZIG: (ZIG_ABI_SIGNATURE, "Zig"),
}


class ReconstructionResult(BaseModel):
    """Structured reasoning trace and clean source code reconstructed from Ghidra artifacts."""

    reasoning_trace: str = Field(min_length=20)
    reconstructed_code: str = Field(min_length=20)


class CodeReconstructor:
    """Reconstructs clean, typed C11/Rust source code solely from Ghidra pseudo-C and disassembly."""

    def __init__(
        self,
        llm_client: AsyncLLMClient,
        config: PipelineConfig | None = None,
    ) -> None:
        self.llm_client = llm_client
        self.config = config or PipelineConfig()
        prompt_path = self.config.prompts_dir / "reconstruct.md"
        self._prompt_template = prompt_path.read_text(encoding="utf-8")

    def build_prompts(
        self,
        decomp: DecompilationResult,
        *,
        source_lang: SourceLang,
        arch: Architecture,
        opt_level: OptLevel,
        repair_feedback: str | None = None,
        previous_code: str | None = None,
    ) -> tuple[str, str]:
        """Return (system_prompt, user_prompt) for reconstruction without source leakage."""
        abi_sig, lang_label = _ABI_MAP[source_lang]

        user_prompt = (
            self._prompt_template.replace("{source_lang}", lang_label)
            .replace("{arch}", arch.value)
            .replace("{opt_level}", opt_level.value)
            .replace("{abi_signature}", abi_sig)
            .replace("{ghidra_pseudo_c}", decomp.decompiled_c)
            .replace("{disassembly}", decomp.disassembly)
        )
        if repair_feedback:
            prev_block = (
                f"\n\nPrevious candidate code:\n```\n{previous_code}\n```" if previous_code else ""
            )
            user_prompt += (
                "\n\n## Previous Verification Failure (Fix This)\n"
                "Your previous reconstruction failed verification with the following diagnostic:\n"
                f"```\n{repair_feedback}\n```"
                f"{prev_block}\n\n"
                "Fix the bug while preserving the exact ABI and bit-for-bit behavior."
            )
        system_prompt = (
            "You are an expert reverse engineer. Reconstruct clean, memory-safe, "
            "bit-for-bit equivalent source code strictly from the provided Ghidra output. "
            "Always reply with a single valid JSON object."
        )
        return system_prompt, user_prompt

    async def reconstruct(
        self,
        decomp: DecompilationResult,
        *,
        source_lang: SourceLang,
        arch: Architecture,
        opt_level: OptLevel,
        temperature: float = 0.2,
        repair_feedback: str | None = None,
        previous_code: str | None = None,
    ) -> ReconstructionResult:
        """Produce a technical reasoning trace and clean source code from stripped Ghidra output."""
        system_prompt, user_prompt = self.build_prompts(
            decomp,
            source_lang=source_lang,
            arch=arch,
            opt_level=opt_level,
            repair_feedback=repair_feedback,
            previous_code=previous_code,
        )

        raw = await self.llm_client.complete_json(
            model=self.config.reconstructor_model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=ReconstructionResult,
            temperature=temperature,
            reasoning_effort=self.config.reconstructor_reasoning_effort,
        )

        cleaned_code = strip_markdown_code_fences(raw.reconstructed_code)
        if "target_fn" not in cleaned_code:
            raise ValueError("Reconstructed code does not define 'target_fn'.")

        return ReconstructionResult(
            reasoning_trace=raw.reasoning_trace.strip(),
            reconstructed_code=cleaned_code,
        )
