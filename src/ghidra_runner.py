"""Python wrapper for Ghidra Headless decompilation and disassembly extraction."""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from src.config import PipelineConfig

_DISASM_INSN_RE = re.compile(r"^0x[0-9a-fA-F]+:\s+(\S+)", re.MULTILINE)
_BRANCH_MNEMONIC_PREFIXES = (
    "j",  # x86_64 jumps (je, jne, jl, jg, jb, ja, jmp, ...)
    "b.",  # aarch64 conditional branches (b.eq, b.ne, b.lt, ...)
    "cbz",  # aarch64 compare-branch zero
    "cbnz",  # aarch64 compare-branch non-zero
    "tbz",  # aarch64 test-bit branch
    "tbnz",  # aarch64 test-bit branch
)


class ComplexityMetrics(BaseModel):
    """Static complexity metrics extracted from Ghidra disassembly and pseudo-C."""

    passed: bool
    reason: str
    disasm_instructions: int = Field(ge=0)
    pseudo_c_lines: int = Field(ge=0)
    branch_count: int = Field(ge=0)
    difficulty: str


def evaluate_complexity_gate(
    result: DecompilationResult,
    config: PipelineConfig | None = None,
) -> ComplexityMetrics:
    """Reject trivial decompilations and classify difficulty (medium/hard)."""
    cfg = config or PipelineConfig()
    mnemonics = [m.lower() for m in _DISASM_INSN_RE.findall(result.disassembly)]
    insn_count = len(mnemonics)
    branch_count = sum(1 for m in mnemonics if m == "b" or m.startswith(_BRANCH_MNEMONIC_PREFIXES))
    pseudo_c_lines = sum(
        1
        for line in result.decompiled_c.splitlines()
        if line.strip() and not line.strip().startswith("//")
    )
    difficulty = "hard" if (insn_count >= 120 or branch_count >= 12) else "medium"

    if insn_count < cfg.min_disasm_instructions:
        return ComplexityMetrics(
            passed=False,
            reason=f"Too trivial: {insn_count} instructions < min {cfg.min_disasm_instructions}",
            disasm_instructions=insn_count,
            pseudo_c_lines=pseudo_c_lines,
            branch_count=branch_count,
            difficulty="trivial",
        )
    if pseudo_c_lines < cfg.min_pseudo_c_lines:
        return ComplexityMetrics(
            passed=False,
            reason=f"Too trivial: {pseudo_c_lines} pseudo-C lines < min {cfg.min_pseudo_c_lines}",
            disasm_instructions=insn_count,
            pseudo_c_lines=pseudo_c_lines,
            branch_count=branch_count,
            difficulty="trivial",
        )
    if branch_count < cfg.min_branch_instructions:
        return ComplexityMetrics(
            passed=False,
            reason=f"Too trivial: {branch_count} branch instructions < min {cfg.min_branch_instructions}",
            disasm_instructions=insn_count,
            pseudo_c_lines=pseudo_c_lines,
            branch_count=branch_count,
            difficulty="trivial",
        )
    return ComplexityMetrics(
        passed=True,
        reason=f"OK (insns={insn_count}, lines={pseudo_c_lines}, branches={branch_count})",
        disasm_instructions=insn_count,
        pseudo_c_lines=pseudo_c_lines,
        branch_count=branch_count,
        difficulty=difficulty,
    )


class GhidraError(RuntimeError):
    """Raised when Ghidra Headless fails to analyze or decompile a binary."""


class GhidraTimeoutError(GhidraError):
    """Raised when Ghidra Headless exceeds the configured timeout."""


class DecompilationResult(BaseModel):
    """Structured output produced by ExportDecomp.py via Ghidra Headless."""

    decompiled_c: str = Field(min_length=1)
    disassembly: str = Field(min_length=1)
    ghidra_signature: str
    entry_address: str
    image_base: str
    target_offset: str
    called_functions: list[str] = Field(default_factory=list)
    program_language: str = ""
    elapsed_seconds: float = Field(ge=0.0)


class GhidraRunner:
    """Executes analyzeHeadless with ExportDecomp.py in an isolated ephemeral project."""

    def __init__(self, config: PipelineConfig | None = None) -> None:
        self.config = config or PipelineConfig()

    def is_available(self) -> bool:
        """Return True if analyzeHeadless exists on the current host."""
        return self.config.analyze_headless_path.is_file()

    def decompile_function(
        self,
        binary_path: Path,
        target_entry_offset: int | str,
        *,
        max_callee_depth: int | None = None,
        timeout_seconds: int | None = None,
        no_analysis: bool = False,
        on_line: Callable[[str], None] | None = None,
    ) -> DecompilationResult:
        """Import a stripped binary into a temporary Ghidra project and extract pseudo-C + disasm."""
        binary_path = binary_path.resolve()
        if not binary_path.is_file():
            raise GhidraError(f"Binary does not exist: {binary_path}")

        headless_bin = self.config.analyze_headless_path
        if not headless_bin.is_file():
            raise GhidraError(
                f"Ghidra analyzeHeadless not found at {headless_bin}. "
                "Set GHIDRA_RE_GHIDRA_INSTALL_DIR or run inside the Docker container."
            )

        scripts_dir = self.config.ghidra_scripts_dir.resolve()
        export_script = scripts_dir / "ExportDecomp.py"
        if not export_script.is_file():
            raise GhidraError(f"Ghidra post-script not found at {export_script}")

        offset_hex = (
            hex(target_entry_offset)
            if isinstance(target_entry_offset, int)
            else target_entry_offset.strip()
        )
        depth = (
            self.config.ghidra_max_callee_depth if max_callee_depth is None else max_callee_depth
        )
        timeout = self.config.ghidra_timeout_seconds if timeout_seconds is None else timeout_seconds
        analysis_timeout = min(15, max(10, timeout // 6)) if timeout_seconds is not None else 30

        run_id = uuid.uuid4().hex[:12]
        start_time = time.monotonic()

        with tempfile.TemporaryDirectory(prefix=f"ghidra_proj_{run_id}_") as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            project_dir = tmp_dir / "project"
            project_dir.mkdir(parents=True, exist_ok=True)
            output_json = tmp_dir / f"out_{run_id}.json"

            cmd = [
                str(headless_bin),
                str(project_dir),
                f"proj_{run_id}",
                "-import",
                str(binary_path),
                *(
                    ["-noanalysis"]
                    if no_analysis
                    else [
                        "-analysisTimeoutPerFile",
                        str(analysis_timeout),
                        "-preScript",
                        "FastPreAnalysis.py",
                    ]
                ),
                "-scriptPath",
                str(scripts_dir),
                "-postScript",
                "ExportDecomp.py",
                offset_hex,
                str(output_json),
                str(depth),
                "-deleteProject",
            ]

            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if on_line is not None else subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            try:
                if on_line is not None:
                    assert proc.stdout is not None
                    lines: list[str] = []
                    deadline = time.monotonic() + timeout
                    for raw_line in proc.stdout:
                        line = raw_line.rstrip("\r\n")
                        lines.append(line)
                        with contextlib.suppress(Exception):
                            on_line(line)
                        if time.monotonic() > deadline:
                            raise subprocess.TimeoutExpired(cmd, timeout)
                    remaining = max(0.1, deadline - time.monotonic())
                    proc.wait(timeout=remaining)
                    stdout = "\n".join(lines)
                    stderr = ""
                else:
                    stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(Exception):
                    proc.communicate(timeout=5)
                raise GhidraTimeoutError(
                    f"Ghidra analyzeHeadless timed out after {timeout}s on {binary_path.name}"
                ) from exc

            elapsed = time.monotonic() - start_time

            if proc.returncode != 0 or not output_json.is_file():
                stderr_tail = "\n".join(stderr.splitlines()[-40:])
                stdout_tail = "\n".join(stdout.splitlines()[-40:])
                raise GhidraError(
                    f"Ghidra analyzeHeadless failed (exit {proc.returncode}) on {binary_path.name}.\n"
                    f"STDOUT (tail):\n{stdout_tail}\n"
                    f"STDERR (tail):\n{stderr_tail}"
                )

            try:
                raw_data = json.loads(output_json.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise GhidraError(f"Invalid JSON exported by ExportDecomp.py: {exc}") from exc

            return DecompilationResult(
                decompiled_c=raw_data["decompiled_c"],
                disassembly=raw_data["disassembly"],
                ghidra_signature=raw_data.get("ghidra_signature", ""),
                entry_address=raw_data.get("entry_address", ""),
                image_base=raw_data.get("image_base", ""),
                target_offset=raw_data.get("target_offset", offset_hex),
                called_functions=raw_data.get("called_functions", []),
                program_language=raw_data.get("program_language", ""),
                elapsed_seconds=round(elapsed, 3),
            )
