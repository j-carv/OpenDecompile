# Contributing to OpenDecompile-Reasoning

Thanks for your interest in improving OpenDecompile-Reasoning! This document explains how to
report problems, propose changes and get a pull request merged.

By participating in this project you agree to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## Ways to contribute

- **Report a bug** – open a [bug report](https://github.com/j-carv/OpenDecompile-Reasoning/issues/new?template=bug_report.yml).
- **Suggest a feature** – open a [feature request](https://github.com/j-carv/OpenDecompile-Reasoning/issues/new?template=feature_request.yml).
- **Report a dataset quality issue** – wrong reconstruction, leakage between splits, trivial samples, etc.
  Use the bug report template and include the sample's `source_group_id` when possible.
- **Improve docs, prompts, tests or code** – open a pull request (see below).
- **Security issues** – do **not** open a public issue. Follow [SECURITY.md](SECURITY.md).

For larger changes (new language/architecture, new domain, changes to the sample schema or the
verification oracle), please open an issue first so the design can be discussed before you invest
time in an implementation.

## Development setup

Requirements: Python 3.12+. The full pipeline (Ghidra, Clang, Rust, Zig, QEMU) is easiest to run
through Docker.

```bash
git clone https://github.com/<your-username>/OpenDecompile-Reasoning.git
cd OpenDecompile-Reasoning
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
```

### Running tests

Unit tests (no external toolchain needed – this is what CI runs):

```bash
pytest tests/test_pipeline.py
```

Full suite, including the Ghidra / compiler / sanitizer smoke tests:

```bash
docker build -f docker/Dockerfile -t ghidra-re-dataset .
docker run --rm ghidra-re-dataset
```

Smoke tests that need a toolchain are skipped automatically when it is missing, so a green local
run outside Docker does not mean those paths were exercised. If your change touches
`compiler.py`, `ghidra_runner.py`, `ghidra_scripts/` or `fuzzer_oracle.py`, please run the Docker
suite and say so in your PR.

### Code style

- Format and lint with [Ruff](https://docs.astral.sh/ruff/): `ruff format .` and `ruff check .`
- Type-check with mypy: `mypy src scripts`
- Line length is 100; target is Python 3.12 (see `pyproject.toml`).
- `src/ghidra_scripts/` runs under **Jython 2.7** inside Ghidra – keep it Python-2 compatible.
- Keep the pipeline deterministic: seed any randomness and never make verification depend on
  wall-clock time or network access.

## Pull request process

`main` is protected: every change lands through a pull request, and direct pushes are blocked.

1. **Fork** the repository and create a branch from `main`
   (e.g. `fix/ghidra-timeout`, `feat/riscv64-support`, `docs/quickstart`).
2. Make focused commits. Add or update tests for any behaviour change.
3. Make sure tests pass and Ruff reports no new issues.
4. Open a pull request against `main` and fill in the template.
5. CI must pass and at least **one maintainer approval** is required. All review conversations
   must be resolved before merging.
6. PRs are merged with **squash** or **rebase** (linear history). The PR title becomes the commit
   message, so please make it descriptive.

### Commit messages

We recommend [Conventional Commits](https://www.conventionalcommits.org/):

```
feat(compiler): add riscv64 target
fix(oracle): compare out_len before out_buf
docs: clarify Codex CLI setup
```

### Never commit

- API keys, tokens or `.env` files
- Generated artifacts: `output/`, `*.parquet`, `*.sqlite3`, compiled binaries
- Source code or binaries you do not have the right to redistribute

## Licensing

This project is licensed under the [Apache License 2.0](LICENSE). By submitting a contribution you
agree that it is licensed under the same terms (see section 5 of the license), and that you have
the right to submit it.
