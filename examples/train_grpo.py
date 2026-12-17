"""RLVR / GRPO training example using OpenDecompile's deterministic FuzzerOracle as the reward.

Because ``FuzzerOracle`` compiles reconstructed code under ASan/UBSan and checks
2,000 inputs bit-for-bit against the ground-truth binary, it provides a 100%
deterministic, verifiable reward signal for GRPO (Group Relative Policy Optimization):

- ``0.0``: missing ``target_fn`` or failed to compile
- ``0.2``: compiles cleanly but fails differential fuzzing or triggers ASan/UBSan
- ``0.5``: compiles cleanly and is ASan/UBSan clean, partial fuzz pass
- ``1.0``: 100% bit-for-bit differential fuzz pass + ASan/UBSan clean

Install training dependencies separately (not bundled in OpenDecompile):
    pip install "trl>=0.15.0" "transformers>=4.48.0" "accelerate>=1.2.0" "peft>=0.14.0"

Run:
    python examples/train_grpo.py \\
      --dataset output/data/train-00000-of-00001.parquet \\
      --model Qwen/Qwen2.5-Coder-7B-Instruct \\
      --output-dir runs/grpo-opendecompile
"""

from __future__ import annotations

import argparse
import re
import tempfile
from pathlib import Path
from typing import Any

from src.compiler import CompilationError, compile_source_to_so
from src.config import Architecture, OptLevel, PipelineConfig, SourceLang
from src.fuzzer_oracle import FuzzerOracle
from src.generator import strip_markdown_code_fences

_CODE_BLOCK_RE = re.compile(r"```[a-zA-Z0-9_+]*\n(.*?)```", re.DOTALL)


def extract_code_from_completion(completion: str) -> str:
    """Extract reconstructed source code from a ``<think>...</think>`` + fenced completion."""
    text = re.sub(r"<think>.*?</think>", "", completion, flags=re.DOTALL).strip()
    matches = _CODE_BLOCK_RE.findall(text)
    if matches:
        return str(matches[-1]).strip()
    return strip_markdown_code_fences(text).strip()


def compute_verifiable_reward(
    completion: str,
    *,
    original_code: str,
    source_lang: SourceLang,
    arch: Architecture,
    opt_level: OptLevel,
    config: PipelineConfig | None = None,
) -> float:
    """Score a single model completion using OpenDecompile's deterministic FuzzerOracle."""
    cfg = config or PipelineConfig()
    candidate = extract_code_from_completion(completion)
    if "target_fn" not in candidate:
        return 0.0

    oracle = FuzzerOracle(cfg)
    with tempfile.TemporaryDirectory(prefix="grpo_reward_") as tmp_str:
        work_dir = Path(tmp_str)
        try:
            artifact = compile_source_to_so(
                original_code,
                work_dir / "orig",
                source_lang=source_lang,
                arch=arch,
                opt_level=opt_level,
                config=cfg,
            )
        except (CompilationError, RuntimeError):
            return 0.0

        result = oracle.verify(
            artifact.unstripped_so,
            candidate,
            original_arch=arch,
            reconstructed_lang=source_lang,
        )
        if result.passed and result.asan_ubsan_clean:
            return 1.0
        if result.asan_ubsan_clean and result.tests_passed > 0:
            return round(0.2 + 0.3 * (result.tests_passed / max(1, cfg.total_fuzz_cases)), 3)
        if "compile" not in (result.failure_reason or "").lower():
            return 0.2
        return 0.0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="GRPO / RLVR training example for OpenDecompile.")
    parser.add_argument("--dataset", type=Path, required=True, help="Path to train Parquet split.")
    parser.add_argument("--model", type=str, default="Qwen/Qwen2.5-Coder-7B-Instruct")
    parser.add_argument("--output-dir", type=Path, default=Path("runs/grpo-opendecompile"))
    parser.add_argument("--max-steps", type=int, default=200)
    args = parser.parse_args(argv)

    try:
        from datasets import load_dataset  # type: ignore[import-untyped]
        from trl import GRPOConfig, GRPOTrainer  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit(
            "Install RLVR dependencies first: pip install trl transformers accelerate peft"
        ) from exc

    ds = load_dataset("parquet", data_files=str(args.dataset), split="train")
    cfg = PipelineConfig()

    def _to_prompt(row: dict[str, Any]) -> dict[str, Any]:
        prompt = (
            f"Target: {row['source_lang']} | ISA: {row['arch']} | Opt: {row['opt_level']}\n\n"
            f"### Stripped Ghidra Pseudo-C\n```c\n{row['ghidra_pseudo_c']}\n```\n\n"
            f"### Disassembly\n```asm\n{row['disassembly']}\n```\n\n"
            "Reason step by step inside <think>...</think> and reconstruct `target_fn`."
        )
        return {"prompt": prompt}

    ds = ds.map(_to_prompt)

    def reward_func(
        completions: list[str],
        original_code: list[str],
        source_lang: list[str],
        arch: list[str],
        opt_level: list[str],
        **_: Any,
    ) -> list[float]:
        return [
            compute_verifiable_reward(
                comp,
                original_code=orig,
                source_lang=SourceLang(lang),
                arch=Architecture(a),
                opt_level=OptLevel(opt),
                config=cfg,
            )
            for comp, orig, lang, a, opt in zip(
                completions, original_code, source_lang, arch, opt_level, strict=True
            )
        ]

    training_args = GRPOConfig(
        output_dir=str(args.output_dir),
        max_steps=args.max_steps,
        per_device_train_batch_size=1,
        num_generations=4,
        logging_steps=5,
    )
    trainer = GRPOTrainer(
        model=args.model,
        reward_funcs=reward_func,
        args=training_args,
        train_dataset=ds,
    )
    trainer.train()


if __name__ == "__main__":
    main()
