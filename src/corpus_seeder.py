"""Real-world open-source corpus seeder for C, C++, Rust, and Zig modules.

Scans a local directory of permissive-licensed source files containing ``target_fn``
so the pipeline can compile, decompile, reconstruct, and fuzz-verify real human-written
algorithms alongside synthetic LLM-generated modules.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from src.config import SourceLang

_EXT_TO_LANG: dict[str, SourceLang] = {
    ".c": SourceLang.C,
    ".cc": SourceLang.CPP,
    ".cpp": SourceLang.CPP,
    ".cxx": SourceLang.CPP,
    ".rs": SourceLang.RUST,
    ".zig": SourceLang.ZIG,
}


@dataclass(frozen=True, slots=True)
class CorpusSeed:
    """Single source module discovered in a user-provided corpus directory."""

    path: Path
    source_lang: SourceLang
    source_code: str


def load_corpus_seeds(
    corpus_dir: Path,
    *,
    langs: list[SourceLang] | None = None,
) -> list[CorpusSeed]:
    """Discover self-contained source files defining ``target_fn`` under ``corpus_dir``."""
    if not corpus_dir.is_dir():
        raise FileNotFoundError(f"Corpus directory not found: {corpus_dir}")

    allowed = set(langs) if langs else set(SourceLang)
    seeds: list[CorpusSeed] = []
    for path in sorted(corpus_dir.rglob("*")):
        if not path.is_file():
            continue
        lang = _EXT_TO_LANG.get(path.suffix.lower())
        if lang is None or lang not in allowed:
            continue
        try:
            code = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "target_fn" not in code:
            continue
        seeds.append(CorpusSeed(path=path, source_lang=lang, source_code=code))
    return seeds
