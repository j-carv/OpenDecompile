"""Convert verified OpenDecompile Parquet or SQLite checkpoints into SFT chat JSONL.

Supports OpenAI / Unsloth ``messages`` format (default) and ``sharegpt`` format,
wrapping ``reasoning_trace`` in ``<think>...</think>`` tags by default.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from rich.console import Console

from src.exporter import CheckpointStore

SYSTEM_PROMPT = (
    "You are an expert reverse engineer. Analyze the provided stripped Ghidra pseudo-C "
    "and disassembly, reason step by step about the data types, control flow, and algorithm, "
    "and reconstruct clean, memory-safe, bit-for-bit equivalent source code."
)


def _format_user_prompt(row: dict[str, Any]) -> str:
    lang = row.get("source_lang", "c")
    arch = row.get("arch", "x86_64")
    opt = row.get("opt_level", "-O2")
    compiler = row.get("compiler", "")
    header = f"Target: {lang} | ISA: {arch} | Opt: {opt}" + (
        f" | Compiler: {compiler}" if compiler else ""
    )
    pseudo_c = str(row.get("ghidra_pseudo_c", "")).strip()
    disasm = str(row.get("disassembly", "")).strip()
    return (
        f"{header}\n\n"
        f"### Stripped Ghidra Pseudo-C\n```c\n{pseudo_c}\n```\n\n"
        f"### Disassembly\n```asm\n{disasm}\n```\n\n"
        f"Reconstruct the original {lang} implementation of `target_fn`."
    )


def _format_assistant_reply(row: dict[str, Any], *, include_think_tags: bool = True) -> str:
    lang = str(row.get("source_lang", "c"))
    trace = str(row.get("reasoning_trace", "")).strip()
    code = str(row.get("reconstructed_code", "")).strip()
    code_block = f"```{lang}\n{code}\n```"
    if include_think_tags and trace:
        return f"<think>\n{trace}\n</think>\n\n{code_block}"
    return code_block


def record_to_chat_example(
    row: dict[str, Any],
    *,
    chat_format: str = "openai",
    include_think_tags: bool = True,
) -> dict[str, Any]:
    """Convert a single dataset record dict into an OpenAI or ShareGPT chat training example."""
    user_msg = _format_user_prompt(row)
    assistant_msg = _format_assistant_reply(row, include_think_tags=include_think_tags)
    meta = {
        "id": row.get("id"),
        "source_group_id": row.get("source_group_id"),
        "domain": row.get("domain"),
        "source_lang": row.get("source_lang"),
        "arch": row.get("arch"),
        "opt_level": row.get("opt_level"),
        "difficulty": row.get("difficulty"),
    }
    if chat_format == "sharegpt":
        return {
            "conversations": [
                {"from": "system", "value": SYSTEM_PROMPT},
                {"from": "human", "value": user_msg},
                {"from": "gpt", "value": assistant_msg},
            ],
            "metadata": meta,
        }
    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
            {"role": "assistant", "content": assistant_msg},
        ],
        "metadata": meta,
    }


def _load_rows(input_path: Path) -> list[dict[str, Any]]:
    if not input_path.is_file():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    if input_path.suffix == ".parquet":
        return list(pq.read_table(input_path).to_pylist())
    if input_path.suffix in (".sqlite3", ".db"):
        store = CheckpointStore(input_path)
        return [r.model_dump() for r in store.load_verified_records()]
    if input_path.suffix == ".jsonl":
        return [
            json.loads(line)
            for line in input_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    raise ValueError(
        f"Unsupported input format: {input_path.suffix} (use .parquet, .sqlite3, or .jsonl)"
    )


def export_chat_jsonl(
    input_path: Path,
    output_path: Path,
    *,
    chat_format: str = "openai",
    include_think_tags: bool = True,
    limit: int | None = None,
) -> int:
    """Export verified records into a chat-formatted JSONL file and return count written."""
    rows = _load_rows(input_path)
    if limit is not None and limit > 0:
        rows = rows[:limit]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            example = record_to_chat_example(
                row,
                chat_format=chat_format,
                include_think_tags=include_think_tags,
            )
            handle.write(json.dumps(example, ensure_ascii=False) + "\n")
    return len(rows)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Export OpenDecompile Parquet/SQLite/JSONL records to SFT chat JSONL."
    )
    parser.add_argument(
        "input",
        type=Path,
        help="Input .parquet, .sqlite3, or .jsonl file.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Output chat JSONL file path.",
    )
    parser.add_argument(
        "--format",
        dest="chat_format",
        choices=["openai", "sharegpt"],
        default="openai",
        help="Chat schema format (default: openai).",
    )
    parser.add_argument(
        "--no-think-tags",
        dest="include_think_tags",
        action="store_false",
        default=True,
        help="Omit <think>reasoning_trace</think> wrapper and output only code.",
    )
    parser.add_argument("--limit", type=int, default=None, help="Optional max records to export.")
    args = parser.parse_args(argv)

    count = export_chat_jsonl(
        args.input,
        args.output,
        chat_format=args.chat_format,
        include_think_tags=args.include_think_tags,
        limit=args.limit,
    )
    Console().print(
        f"[bold green]Exported {count} chat example(s)[/bold green] "
        f"({args.chat_format}) -> {args.output}"
    )


if __name__ == "__main__":
    main()
