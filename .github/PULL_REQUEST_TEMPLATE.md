## Summary

<!-- What does this PR change and why? Link related issues, e.g. "Closes #123". -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Dataset / prompt quality improvement
- [ ] Refactor (no behaviour change)
- [ ] Documentation
- [ ] CI / tooling

## How was this tested?

- [ ] `pytest tests/test_pipeline.py`
- [ ] Full Docker suite (`docker run --rm ghidra-re-dataset`) – required if touching the compiler, Ghidra or fuzzer oracle
- [ ] `ruff check .` / `ruff format --check .` on the changed files

<!-- Describe anything else you ran, and paste relevant output. -->

## Checklist

- [ ] I have read [CONTRIBUTING.md](../CONTRIBUTING.md)
- [ ] My change keeps the pipeline deterministic
- [ ] I did not commit secrets, generated datasets or binaries
- [ ] I updated docs / the dataset card if the sample schema or behaviour changed
