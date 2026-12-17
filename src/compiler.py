"""Multi-architecture C and Rust compilation, symbol offset extraction, and stripping."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from pydantic import BaseModel, Field

from src.config import Architecture, CompilerToolchain, OptLevel, PipelineConfig, SourceLang


class CompilationError(RuntimeError):
    """Raised when compiling, inspecting, or stripping a binary fails."""


class CompiledArtifact(BaseModel):
    """Paths and metadata produced by compiling a target_fn source file."""

    source_lang: SourceLang
    arch: Architecture
    opt_level: OptLevel
    compiler: CompilerToolchain
    unstripped_so: Path
    stripped_so: Path
    entry_offset: int = Field(description="ELF virtual address / offset of target_fn before strip.")
    symbol_name: str = "target_fn"


_NM_LINE_RE = re.compile(r"^([0-9a-fA-F]+)\s+[TtWw]\s+(\S+)$")


def _run_cmd(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise CompilationError(f"Required tool not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise CompilationError(f"Command timed out after {timeout}s: {' '.join(cmd)}") from exc

    if proc.returncode != 0:
        raise CompilationError(
            f"Command failed (exit {proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def extract_symbol_offset(binary_path: Path, symbol_name: str = "target_fn") -> int:
    """Extract the virtual address/offset of a defined function symbol from an ELF binary."""
    nm_bin = shutil.which("nm") or "nm"
    for extra_flags in (["--defined-only", "-n"], ["-D", "--defined-only", "-n"]):
        proc = _run_cmd([nm_bin, *extra_flags, str(binary_path)], timeout=15)
        for line in proc.stdout.splitlines():
            match = _NM_LINE_RE.match(line.strip())
            if match and match.group(2) == symbol_name:
                return int(match.group(1), 16)

    raise CompilationError(
        f"Symbol '{symbol_name}' not found in {binary_path}. "
        "Ensure target_fn has external C linkage (and #[no_mangle] pub extern \"C\" in Rust)."
    )


def strip_binary(input_so: Path, output_so: Path, arch: Architecture) -> Path:
    """Strip all symbols and debug info from a shared library for Ghidra analysis."""
    shutil.copy2(input_so, output_so)
    strip_bin = "aarch64-linux-gnu-strip" if arch == Architecture.AARCH64 else "strip"
    if shutil.which(strip_bin) is None:
        strip_bin = "strip"
    _run_cmd([strip_bin, "--strip-all", str(output_so)], timeout=15)
    return output_so


def compile_source_to_so(
    source_code: str,
    output_dir: Path,
    *,
    source_lang: SourceLang = SourceLang.C,
    arch: Architecture = Architecture.X86_64,
    opt_level: OptLevel = OptLevel.O2,
    compiler_toolchain: CompilerToolchain | None = None,
    symbol_name: str = "target_fn",
    config: PipelineConfig | None = None,
) -> CompiledArtifact:
    """Compile C11/C++20/Rust/Zig source into unstripped + stripped .so with entry offset."""
    cfg = config or PipelineConfig()
    output_dir.mkdir(parents=True, exist_ok=True)

    ext_map = {
        SourceLang.C: "c",
        SourceLang.CPP: "cpp",
        SourceLang.RUST: "rs",
        SourceLang.ZIG: "zig",
    }
    ext = ext_map[source_lang]
    src_path = output_dir / f"module.{ext}"
    src_path.write_text(source_code, encoding="utf-8")

    # Resolve compiler toolchain (allows mixing GCC and Clang on x86_64 for C/C++)
    if source_lang in (SourceLang.C, SourceLang.CPP):
        if arch == Architecture.AARCH64:
            resolved_tc = CompilerToolchain.GCC
        elif compiler_toolchain in (CompilerToolchain.GCC, CompilerToolchain.CLANG):
            resolved_tc = compiler_toolchain
        else:
            resolved_tc = CompilerToolchain.CLANG
    elif source_lang == SourceLang.RUST:
        resolved_tc = CompilerToolchain.RUSTC
    else:
        resolved_tc = CompilerToolchain.ZIG

    opt_tag = opt_level.value.lstrip("-")
    unstripped_so = output_dir / f"target_{arch.value}_{resolved_tc.value}_{opt_tag}.so"
    stripped_so = output_dir / f"target_{arch.value}_{resolved_tc.value}_{opt_tag}.stripped.so"

    extra_flags: list[str] = []
    if cfg.omit_frame_pointer:
        extra_flags.append("-fomit-frame-pointer")
    if cfg.enable_lto:
        extra_flags.append("-flto")
    if cfg.extra_c_flags:
        extra_flags.extend(cfg.extra_c_flags)

    if source_lang == SourceLang.C:
        if arch == Architecture.AARCH64:
            compiler = cfg.c_compiler_aarch64
        elif resolved_tc == CompilerToolchain.GCC:
            compiler = cfg.c_compiler_x86_64_gcc
        else:
            compiler = cfg.c_compiler_x86_64
        cmd = [
            compiler,
            "-std=c11",
            opt_level.value,
            "-fPIC",
            "-shared",
            "-Wall",
            "-Wextra",
            "-fno-ident",
            *extra_flags,
            str(src_path),
            "-o",
            str(unstripped_so),
        ]
    elif source_lang == SourceLang.CPP:
        if arch == Architecture.AARCH64:
            compiler = cfg.cpp_compiler_aarch64
        elif resolved_tc == CompilerToolchain.GCC:
            compiler = cfg.cpp_compiler_x86_64_gcc
        else:
            compiler = cfg.cpp_compiler_x86_64
        cmd = [
            compiler,
            "-std=c++20",
            opt_level.value,
            "-fno-exceptions",
            "-fno-rtti",
            "-fPIC",
            "-shared",
            "-Wall",
            "-Wextra",
            "-fno-ident",
            *extra_flags,
            str(src_path),
            "-o",
            str(unstripped_so),
        ]
    elif source_lang == SourceLang.RUST:
        rust_target = (
            "x86_64-unknown-linux-gnu"
            if arch == Architecture.X86_64
            else "aarch64-unknown-linux-gnu"
        )
        rust_opt_map = {
            OptLevel.O0: "0",
            OptLevel.O1: "1",
            OptLevel.OS: "s",
            OptLevel.O2: "2",
            OptLevel.O3: "3",
        }
        cmd = [
            cfg.rust_compiler,
            "--edition=2021",
            "--crate-type=cdylib",
            f"--target={rust_target}",
            "-C",
            f"opt-level={rust_opt_map[opt_level]}",
            "-C",
            "panic=abort",
            "-C",
            "lto=thin",
            "-C",
            "codegen-units=1",
            str(src_path),
            "-o",
            str(unstripped_so),
        ]
        if arch == Architecture.AARCH64:
            cmd.extend(["-C", "linker=aarch64-linux-gnu-gcc"])
    else:
        zig_target = "x86_64-linux-gnu" if arch == Architecture.X86_64 else "aarch64-linux-gnu"
        zig_opt_map = {
            OptLevel.O0: "Debug",
            OptLevel.O1: "ReleaseSafe",
            OptLevel.OS: "ReleaseSmall",
            OptLevel.O2: "ReleaseSafe",
            OptLevel.O3: "ReleaseFast",
        }
        cmd = [
            cfg.zig_compiler,
            "build-lib",
            "-dynamic",
            "-fPIC",
            "-target",
            zig_target,
            "-O",
            zig_opt_map[opt_level],
            f"-femit-bin={unstripped_so}",
            str(src_path),
        ]

    _run_cmd(cmd, timeout=cfg.compile_timeout_seconds)
    entry_offset = extract_symbol_offset(unstripped_so, symbol_name=symbol_name)
    strip_binary(unstripped_so, stripped_so, arch=arch)

    return CompiledArtifact(
        source_lang=source_lang,
        arch=arch,
        opt_level=opt_level,
        compiler=resolved_tc,
        unstripped_so=unstripped_so,
        stripped_so=stripped_so,
        entry_offset=entry_offset,
        symbol_name=symbol_name,
    )
