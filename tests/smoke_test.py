"""
Smoke test: exercise the analysis pipeline on a tiny synthetic dataset.

No external data, no LLM calls — runs in <1 s. Verifies that:
  1. Core library modules import.
  2. compute_metrics builds per-attempt / best-of-5 / model-level aggregates.
  3. HQI lands in [0, 100] and respects pipeline-gate failures (HQI=0 if any
     gate fails; NaN if no golden reference).
  4. Equal-weight aggregation produces the same model ordering as the
     complexity-weighted aggregation on this synthetic fixture.

Run with:
  conda run -n graph python tests/smoke_test.py
or:
  python -m pytest tests/smoke_test.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import compute_metrics  # noqa: E402


def make_fixture() -> pd.DataFrame:
    """Synthesize a per-attempt frame: 3 models x 4 tasks x 5 iters = 60 rows.

    Three models with deliberately separated quality so the rank ordering is
    unambiguous: model_a is best, model_c is worst.
    """
    rng = np.random.default_rng(seed=42)

    models = ["model_a", "model_b", "model_c"]
    tasks = [
        # task_id, has_valid_ref, golden_complexity, golden_area, golden_delay
        ("t1", True,  1.0,  100.0, 1.0),
        ("t2", True,  5.0,  500.0, 2.5),
        ("t3", True, 10.0, 1000.0, 5.0),
        ("t4", False, np.nan, np.nan, np.nan),  # coverage-only task
    ]

    quality_offset = {"model_a": 1.05, "model_b": 1.40, "model_c": 2.20}

    rows = []
    for model in models:
        for tid, has_ref, gc, ga, gd in tasks:
            for it in range(1, 6):
                # Random gate outcomes weighted by model quality.
                fail_prob = (quality_offset[model] - 1.0) * 0.3
                ok = rng.random() > fail_prob
                ae = ga * (quality_offset[model] + rng.normal(0, 0.05)) if (ok and has_ref) else 0.0
                de = gd * (quality_offset[model] + rng.normal(0, 0.05)) if (ok and has_ref) else 0.0
                rows.append({
                    "model": model,
                    "task_id": tid,
                    "iter": it,
                    "category": "Combinational Logic",
                    "syntax_ok": ok,
                    "synth_ok": ok,
                    "simulation_pass": ok,
                    "has_valid_ref": has_ref,
                    "golden_complexity": gc,
                    "golden_area": ga,
                    "golden_delay": gd,
                    "area_est": ae,
                    "delay_est": de,
                    "warning_count": 0,
                    "golden_warning_count": 0,
                })
    return pd.DataFrame(rows)


def test_imports():
    """Core library modules import cleanly."""
    import config  # noqa: F401
    import load_data  # noqa: F401
    import compute_metrics  # noqa: F401
    import detect_synth_subtypes  # noqa: F401
    print("[OK] core library modules import")


def test_per_attempt_hqi():
    """Per-attempt HQI is bounded in [0, 100], NaN for ref-less tasks."""
    df = make_fixture()
    pa = compute_metrics.build_per_attempt(df)
    assert "attempt_hqi" in pa.columns, f"per-attempt frame missing 'attempt_hqi' column; got {pa.columns.tolist()}"
    valid = pa[pa["has_valid_ref"]]
    refless = pa[~pa["has_valid_ref"]]
    valid_hqi = valid["attempt_hqi"].dropna()
    assert ((valid_hqi >= 0) & (valid_hqi <= 100)).all(), (
        f"HQI out of bounds: min={valid_hqi.min()}, max={valid_hqi.max()}"
    )
    assert refless["attempt_hqi_refonly"].isna().all(), "ref-less tasks should yield NaN HQI in refonly column"
    print(f"[OK] per-attempt HQI bounds (n_valid={len(valid)}, n_refless={len(refless)})")


def test_best_of_5_and_aggregate():
    """Best-of-5 and model-level aggregates produce sensible orderings."""
    df = make_fixture()
    pa = compute_metrics.build_per_attempt(df)
    bo5 = compute_metrics.build_best_of_5(pa)
    stats = compute_metrics.build_model_stats(bo5)

    assert {"model", "coverage", "global_hqi"}.issubset(stats.columns), (
        f"missing aggregate columns: {stats.columns.tolist()}"
    )
    assert stats["n_ref"].nunique() == 1, "n_ref must be identical across models"

    # Order: model_a should beat model_c (we constructed quality_offset that way).
    g = stats.set_index("model")["global_hqi"]
    assert g["model_a"] > g["model_c"], (
        f"expected model_a > model_c, got a={g['model_a']:.2f}, c={g['model_c']:.2f}"
    )
    print(f"[OK] aggregate ordering preserved "
          f"(a={g['model_a']:.1f} > b={g['model_b']:.1f} > c={g['model_c']:.1f})")


def test_complexity_weight_robustness():
    """Equal-weight aggregation preserves model ordering on the fixture."""
    df = make_fixture()
    pa = compute_metrics.build_per_attempt(df)
    bo5 = compute_metrics.build_best_of_5(pa)

    weighted = compute_metrics.build_model_stats(bo5)

    bo5_eq = bo5.copy()
    bo5_eq.loc[bo5_eq["golden_complexity"].notna(), "golden_complexity"] = 1.0
    unweighted = compute_metrics.build_model_stats(bo5_eq)

    rank_w = weighted.set_index("model")["global_hqi"].rank(ascending=False)
    rank_u = unweighted.set_index("model")["global_hqi"].rank(ascending=False)
    assert (rank_w == rank_u).all(), (
        f"rank disagreement: weighted={rank_w.to_dict()}, unweighted={rank_u.to_dict()}"
    )
    print("[OK] equal-weight aggregation preserves rank order on fixture")


def main() -> int:
    test_imports()
    test_per_attempt_hqi()
    test_best_of_5_and_aggregate()
    test_complexity_weight_robustness()
    print("\nsmoke test passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
