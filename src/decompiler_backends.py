"""Pluggable decompiler backends (Ghidra Headless, Radare2/r2ghidra, and angr).

All backends return the same ``DecompilationResult`` contract so the pipeline and
Playground can switch decompilers without changing downstream reconstruction or
verification logic.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Protocol

from src.config import DecompilerBackend, PipelineConfig
from src.ghidra_runner import DecompilationResult, GhidraError, GhidraRunner


class DecompilerProtocol(Protocol):
    """Common interface implemented by all decompiler backends."""

    def decompile_function(
        self,
        binary_path: Path,
        entry_offset: int,
        /,
    ) -> DecompilationResult: ...


class Radare2Decompiler:
    """Optional Radare2 (`r2`) backend using `pdg` (r2ghidra) or `pdc` + `pdf` disassembly."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self.config = config or PipelineConfig()

    def decompile_function(
        self,
        binary_path: Path,
        entry_offset: int,
        *,
        symbol_name: str = "target_fn",
    ) -> DecompilationResult:
        _ = symbol_name
        r2_bin = shutil.which("r2") or shutil.which("radare2")
        if r2_bin is None:
            raise GhidraError(
                "Radare2 ('r2') not found on PATH. Install radare2 + r2ghidra or use --decompiler ghidra."
            )
        start = time.monotonic()
        seek = f"s entry0+{hex(entry_offset)}" if entry_offset else "s entry0"
        cmds = f"aaa; {seek}; pdg || pdc"
        proc = subprocess.run(
            [r2_bin, "-q", "-c", cmds, str(binary_path)],
            capture_output=True,
            text=True,
            timeout=self.config.ghidra_timeout_seconds,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise GhidraError(f"Radare2 decompilation failed: {proc.stderr.strip()}")

        disasm_proc = subprocess.run(
            [r2_bin, "-q", "-c", f"aaa; {seek}; pdf", str(binary_path)],
            capture_output=True,
            text=True,
            timeout=self.config.ghidra_timeout_seconds,
            check=False,
        )
        elapsed = time.monotonic() - start
        return DecompilationResult(
            decompiled_c=proc.stdout.strip(),
            disassembly=disasm_proc.stdout.strip(),
            ghidra_signature="",
            entry_address=hex(entry_offset),
            image_base="0x0",
            target_offset=hex(entry_offset),
            elapsed_seconds=elapsed,
        )


class AngrDecompiler:
    """Optional angr headless decompiler backend (requires ``pip install angr``)."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self.config = config or PipelineConfig()

    def decompile_function(
        self,
        binary_path: Path,
        entry_offset: int,
        *,
        symbol_name: str = "target_fn",
    ) -> DecompilationResult:
        _ = symbol_name
        try:
            import angr  # type: ignore[import-not-found]
        except ImportError as exc:
            raise GhidraError(
                "angr is not installed. Run `pip install angr` or use --decompiler ghidra."
            ) from exc

        start = time.monotonic()
        proj = angr.Project(str(binary_path), auto_load_libs=False)
        cfg = proj.analyses.CFGFast(normalize=True)
        base = int(proj.loader.main_object.mapped_base)
        target_addr = base + entry_offset
        func = cfg.kb.functions.get(target_addr)
        if func is None:
            raise GhidraError(f"angr could not locate function at {hex(target_addr)}")
        dec = proj.analyses.Decompiler(func, cfg=cfg.model)
        pseudo_c = str(dec.codegen.text) if getattr(dec, "codegen", None) else ""
        if not pseudo_c.strip():
            raise GhidraError(f"angr produced empty decompilation for {hex(target_addr)}")

        disasm_lines: list[str] = []
        for block in func.blocks:
            for insn in block.capstone.insns:
                disasm_lines.append(f"{hex(insn.address - base)}: {insn.mnemonic} {insn.op_str}")
        elapsed = time.monotonic() - start
        return DecompilationResult(
            decompiled_c=pseudo_c.strip(),
            disassembly="\n".join(disasm_lines),
            ghidra_signature="",
            entry_address=hex(target_addr),
            image_base=hex(base),
            target_offset=hex(entry_offset),
            elapsed_seconds=elapsed,
        )


def create_decompiler(config: PipelineConfig) -> DecompilerProtocol:
    """Instantiate the configured decompiler backend."""
    if config.decompiler_backend == DecompilerBackend.RADARE2:
        return Radare2Decompiler(config)
    if config.decompiler_backend == DecompilerBackend.ANGR:
        return AngrDecompiler(config)
    return GhidraRunner(config)
