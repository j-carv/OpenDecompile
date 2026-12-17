# OpenDecompile-Bench Leaderboard

Deterministic reverse-engineering & decompilation benchmark scored by **2,000-case ASan/UBSan differential fuzzing** (`scripts/eval_model.py`) on the zero-leakage `test` split.

| Rank | Model | Evaluated | pass@1 | `x86_64` | `aarch64` | `C` | `C++` | `Rust` | `Zig` | `-O0` | `-O2` | `-O3` |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| — | *(Run `scripts/eval_model.py` and regenerate with `scripts/render_leaderboard.py`)* | — | — | — | — | — | — | — | — | — | — | — |

## Reproduce & Submit

```bash
# 1. Evaluate a model on the test split inside Docker
docker compose run --rm pipeline \
  python -m scripts.eval_model /workspace/output/data/test-00000-of-00001.parquet \
    --backend openrouter \
    --model "your-model-id" \
    --output-json /workspace/output/eval_model.json

# 2. Regenerate BENCHMARK.md from one or more JSON reports
python -m scripts.render_leaderboard output/eval_*.json -o BENCHMARK.md
```
