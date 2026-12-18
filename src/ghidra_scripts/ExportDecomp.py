# -*- coding: utf-8 -*-
# Ghidra Headless post-script (Jython 2.7 compatible)
# Extracts decompiled pseudo-C and relative disassembly for a target function
# (plus internal non-PLT callees) from a stripped ELF shared library.
#
# Usage via analyzeHeadless:
#   -postScript ExportDecomp.py <target_entry_offset_hex_or_int> <output_json_path> [max_callee_depth]

import json
import os

from ghidra.app.decompiler import DecompInterface, DecompileOptions
from ghidra.util.task import ConsoleTaskMonitor


IGNORED_SECTIONS = set([".plt", ".plt.got", ".plt.sec", ".init", ".fini"])
PREFERRED_ENTRY_NAMES = (
    "target_fn",
    "main",
    "wmain",
    "WinMain",
    "wWinMain",
    "_main",
    "DllMain",
    "entry",
    "_start",
)


def parse_offset(raw_value):
    text = str(raw_value).strip()
    if text.lower() == "auto" or text == "":
        return 0
    if text.startswith("0x") or text.startswith("0X"):
        return int(text, 16)
    return int(text, 10)


def _is_executable_addr(program, addr):
    if addr is None:
        return False
    memory = program.getMemory()
    if not memory.contains(addr):
        return False
    block = memory.getBlock(addr)
    return block is not None and block.isExecute()


def find_auto_entry_address(program):
    """Locate a sensible entry-point function for real PE/ELF/Mach-O binaries."""
    sym_table = program.getSymbolTable()
    fm = program.getFunctionManager()

    # 1. Prefer well-known entry symbols (main, WinMain, entry, _start, etc.)
    for name in PREFERRED_ENTRY_NAMES:
        syms = sym_table.getSymbols(name)
        while syms.hasNext():
            sym = syms.next()
            if sym.isExternal():
                continue
            addr = sym.getAddress()
            if _is_executable_addr(program, addr):
                return addr

    # 2. Fall back to declared external entry points (PE AddressOfEntryPoint / ELF e_entry)
    entries = sym_table.getExternalEntryPointIterator()
    while entries.hasNext():
        addr = entries.next()
        if _is_executable_addr(program, addr):
            return addr

    # 3. Last resort: first non-external, non-thunk executable function
    funcs = fm.getFunctions(True)
    while funcs.hasNext():
        func = funcs.next()
        if func.isExternal() or func.isThunk():
            continue
        addr = func.getEntryPoint()
        if _is_executable_addr(program, addr):
            return addr

    return None


def resolve_target_address(program, offset_int):
    image_base = program.getImageBase()
    memory = program.getMemory()

    candidates = []
    if image_base is not None:
        rebased = image_base.add(offset_int)
        candidates.append(rebased)
    direct = toAddr(offset_int)
    if direct not in candidates:
        candidates.append(direct)

    for addr in candidates:
        if _is_executable_addr(program, addr):
            return addr

    # For real-world executables (PE/ELF/Mach-O), offset 0 points at the file header (e.g. MZ).
    # Automatically jump to the real entry point / main function when offset 0 isn't executable.
    if offset_int == 0:
        auto_addr = find_auto_entry_address(program)
        if auto_addr is not None:
            println("ExportDecomp: auto-detected entry point at {}".format(auto_addr))
            return auto_addr

    for addr in candidates:
        if addr is not None and memory.contains(addr):
            return addr

    return None


def ensure_function_at(program, addr):
    fm = program.getFunctionManager()
    func = fm.getFunctionAt(addr)
    if func is not None:
        return func

    func = fm.getFunctionContaining(addr)
    if func is not None and func.getEntryPoint().equals(addr):
        return func

    # Disassemble and create function if auto-analysis missed a stripped entry point
    disassemble(addr)
    created = createFunction(addr, "FUN_{:x}".format(addr.getOffset()))
    if created is not None:
        return created

    return fm.getFunctionContaining(addr)


def is_internal_helper(program, func):
    if func is None:
        return False
    if func.isExternal() or func.isThunk():
        return False

    entry = func.getEntryPoint()
    block = program.getMemory().getBlock(entry)
    if block is None or not block.isExecute():
        return False
    if block.getName() in IGNORED_SECTIONS:
        return False
    return True


def collect_functions(program, root_func, max_depth, task_monitor, max_functions=12):
    ordered = [root_func]
    seen = set([root_func.getEntryPoint().getOffset()])
    queue = [(root_func, 0)]

    while queue and len(ordered) < max_functions:
        current, depth = queue.pop(0)
        if depth >= max_depth:
            continue

        called = current.getCalledFunctions(task_monitor)
        # Sort callees by entry point for deterministic output
        sorted_callees = sorted(
            [f for f in called],
            key=lambda f: f.getEntryPoint().getOffset(),
        )
        for callee in sorted_callees:
            if len(ordered) >= max_functions:
                break
            if not is_internal_helper(program, callee):
                continue
            key = callee.getEntryPoint().getOffset()
            if key in seen:
                continue
            seen.add(key)
            ordered.append(callee)
            queue.append((callee, depth + 1))

    return ordered


def extract_disassembly(program, func):
    listing = program.getListing()
    entry_offset = func.getEntryPoint().getOffset()
    lines = []

    instructions = listing.getInstructions(func.getBody(), True)
    while instructions.hasNext():
        ins = instructions.next()
        rel_addr = ins.getAddress().getOffset() - entry_offset
        lines.append("0x{:04x}: {}".format(rel_addr, ins.toString()))

    return "\n".join(lines)


def decompile_function(decomp, func, task_monitor, timeout_sec=60):
    res = decomp.decompileFunction(func, timeout_sec, task_monitor)
    if res is None or not res.decompileCompleted():
        err_msg = res.getErrorMessage() if res is not None else "Decompiler returned None"
        raise RuntimeError(
            "Decompilation failed for {} at {}: {}".format(
                func.getName(), func.getEntryPoint(), err_msg
            )
        )
    decomp_func = res.getDecompiledFunction()
    if decomp_func is None:
        raise RuntimeError("No DecompiledFunction returned for {}".format(func.getName()))
    return decomp_func.getC().strip(), decomp_func.getSignature().strip()


def write_json_atomic(output_path, payload):
    parent = os.path.dirname(os.path.abspath(output_path))
    if parent and not os.path.exists(parent):
        os.makedirs(parent)
    tmp_path = output_path + ".tmp"
    with open(tmp_path, "w") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
    if os.path.exists(output_path):
        os.remove(output_path)
    os.rename(tmp_path, output_path)


def main():
    args = getScriptArgs()
    if len(args) < 2:
        raise ValueError(
            "Expected arguments: <target_entry_offset> <output_json_path> [max_callee_depth]"
        )

    target_offset = parse_offset(args[0])
    output_path = str(args[1])
    max_depth = int(args[2]) if len(args) >= 3 else 2

    program = currentProgram
    if program is None:
        raise RuntimeError("currentProgram is None")

    task_monitor = monitor if monitor is not None else ConsoleTaskMonitor()
    target_addr = resolve_target_address(program, target_offset)
    if target_addr is None:
        raise RuntimeError(
            "Could not map target offset 0x{:x} into program memory (image base: {})".format(
                target_offset, program.getImageBase()
            )
        )

    root_func = ensure_function_at(program, target_addr)
    if root_func is None:
        raise RuntimeError(
            "Failed to locate or create function at address {}".format(target_addr)
        )

    max_funcs = 2 if max_depth <= 1 else 12
    decomp_timeout = 20 if max_depth <= 1 else 60
    functions = collect_functions(
        program, root_func, max_depth, task_monitor, max_functions=max_funcs
    )

    decomp = DecompInterface()
    options = DecompileOptions()
    decomp.setOptions(options)
    decomp.toggleCCode(True)
    decomp.toggleSyntaxTree(True)
    decomp.setSimplificationStyle("decompile")

    if not decomp.openProgram(program):
        raise RuntimeError("Failed to initialize DecompInterface for program")

    try:
        c_blocks = []
        disasm_blocks = []
        called_names = []
        root_signature = ""

        for idx, func in enumerate(functions):
            println(
                "ExportDecomp: decompiling {} ({}/{})".format(
                    func.getName(), idx + 1, len(functions)
                )
            )
            c_code, signature = decompile_function(
                decomp, func, task_monitor, timeout_sec=decomp_timeout
            )
            disasm_text = extract_disassembly(program, func)

            if idx == 0:
                root_signature = signature
            else:
                called_names.append(func.getName())

            header = "// Function: {} @ 0x{:x}".format(
                func.getName(), func.getEntryPoint().getOffset()
            )
            c_blocks.append("{}\n{}".format(header, c_code))
            disasm_blocks.append("; Function: {} @ 0x{:x}\n{}".format(
                func.getName(), func.getEntryPoint().getOffset(), disasm_text
            ))

        image_base_offset = program.getImageBase().getOffset()
        payload = {
            "decompiled_c": "\n\n".join(c_blocks),
            "disassembly": "\n\n".join(disasm_blocks),
            "ghidra_signature": root_signature,
            "entry_address": "0x{:x}".format(root_func.getEntryPoint().getOffset()),
            "image_base": "0x{:x}".format(image_base_offset),
            "target_offset": "0x{:x}".format(target_offset),
            "called_functions": called_names,
            "program_language": str(program.getLanguageID()),
        }
        write_json_atomic(output_path, payload)
        println("ExportDecomp: wrote decompilation output to {}".format(output_path))
    finally:
        decomp.dispose()


main()
