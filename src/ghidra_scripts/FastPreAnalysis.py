# -*- coding: utf-8 -*-
# Ghidra Headless pre-script (Jython 2.7 compatible)
# Disables heavy analyzers that provide no value on stripped ELF shared libraries,
# significantly reducing per-binary analysis time.

DISABLED_ANALYZERS = [
    "DWARF",
    "PDB Universal",
    "Demangler GNU",
    "GCC Exception Handlers",
    "Embedded Media",
    "ASCII Strings",
    "Aggressive Instruction Finder",
    "WindowsResourceReference",
    "Windows x86 PE RTTI Analyzer",
    "Function ID",
]


def main():
    options = getCurrentAnalysisOptionsAndValues(currentProgram)
    for name in DISABLED_ANALYZERS:
        if name in options:
            setAnalysisOption(currentProgram, name, "false")


main()
