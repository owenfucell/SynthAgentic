"""
HQI weight sensitivity analysis.

Tests whether model rankings are robust to changes in the area/delay/warning
weight coefficients in the HQI formula.

Usage:
    conda run -n graph python scripts/hqi_sensitivity.py
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from scipy.stats import spearmanr, kendalltau
from load_data import load_combined
from compute_metrics import build_per_attempt, build_best_of_5, build_model_stats

# Weight configurations to test: (W_AREA, W_DELAY, W_WARN, label)
WEIGHT_CONFIGS = [
    (0.5,  0.5,  0.1,  "default (0.5/0.5/0.1)"),
    (0.7,  0.3,  0.1,  "area-heavy (0.7/0.3/0.1)"),
    (0.3,  0.7,  0.1,  "delay-heavy (0.3/0.7/0.1)"),
    (0.5,  0.5,  0.0,  "no-warning (0.5/0.5/0.0)"),
    (0.5,  0.5,  0.3,  "high-warning (0.5/0.5/0.3)"),
    (1.0,  0.0,  0.1,  "area-only (1.0/0.0/0.1)"),
    (0.0,  1.0,  0.1,  "delay-only (0.0/1.0/0.1)"),
    (0.5,  0.5,  0.5,  "very-high-warning (0.5/0.5/0.5)"),
    (0.6,  0.4,  0.1,  "slight-area (0.6/0.4/0.1)"),
    (0.4,  0.6,  0.1,  "slight-delay (0.4/0.6/0.1)"),
]


def calc_hqi_with_weights(row, w_area, w_delay, w_warn):
    """Single-attempt HQI with custom weights."""
    if not (row.get('syntax_ok', False)
            and row.get('synth_ok', False)
            and row['simulation_pass']):
        return 0.0

    ga, gd = row['golden_area'], row['golden_delay']
    if pd.isna(ga) or ga <= 0 or pd.isna(gd) or gd <= 0:
        return np.nan

    ae = row.get('area_est', 0)
    de = row.get('delay_est', 0)
    if pd.isna(ae) or pd.isna(de):
        return 0.0

    warn_abs = 0 if pd.isna(row.get('warning_count', np.nan)) else row['warning_count']
    warn_golden = 0 if pd.isna(row.get('golden_warning', np.nan)) else row['golden_warning']
    warn_delta = max(0, warn_abs - warn_golden)

    cost = w_area * (ae / ga) + w_delay * (de / gd) + w_warn * warn_delta
    return float(min(100.0 / cost, 100.0)) if cost > 0 else 0.0


def run_with_weights(df_raw, w_area, w_delay, w_warn):
    """Compute Global HQI ranking for a given weight configuration."""
    df = df_raw.copy()
    df['has_valid_ref'] = (
        df['golden_area'].notna() & (df['golden_area'] > 0) &
        df['golden_delay'].notna() & (df['golden_delay'] > 0)
    )
    df['attempt_hqi'] = df.apply(
        lambda r: calc_hqi_with_weights(r, w_area, w_delay, w_warn), axis=1
    )
    df['attempt_hqi_refonly'] = df['attempt_hqi'].where(df['has_valid_ref'], other=np.nan)

    best5 = build_best_of_5(df)
    stats = build_model_stats(best5)
    return stats[['model', 'global_hqi', 'coverage']].copy()


def main():
    print("Loading data...")
    df_raw = load_combined()
    print(f"Loaded {len(df_raw)} rows\n")

    # Compute all configurations
    results = {}
    for w_a, w_d, w_w, label in WEIGHT_CONFIGS:
        print(f"  Computing: {label} ...", end=" ", flush=True)
        stats = run_with_weights(df_raw, w_a, w_d, w_w)
        results[label] = stats
        print(f"done (top: {stats.iloc[0]['model']} = {stats.iloc[0]['global_hqi']:.1f})")

    # Reference = default config
    ref_label = WEIGHT_CONFIGS[0][3]
    ref = results[ref_label].set_index('model')['global_hqi']

    print("\n" + "=" * 80)
    print("RANKING STABILITY (vs default weights 0.5/0.5/0.1)")
    print("=" * 80)
    print(f"{'Configuration':<35} {'Spearman ρ':>10} {'Kendall τ':>10} {'Max Δrank':>10} {'Top-1':>20}")
    print("-" * 95)

    for w_a, w_d, w_w, label in WEIGHT_CONFIGS:
        alt = results[label].set_index('model')['global_hqi']
        # Align on common models
        common = ref.index.intersection(alt.index)
        r_ref = ref.loc[common]
        r_alt = alt.loc[common]

        rho, _ = spearmanr(r_ref, r_alt)
        tau, _ = kendalltau(r_ref, r_alt)

        # Max rank displacement
        rank_ref = r_ref.rank(ascending=False).astype(int)
        rank_alt = r_alt.rank(ascending=False).astype(int)
        max_delta = (rank_ref - rank_alt).abs().max()

        top1 = results[label].iloc[0]['model']

        marker = "" if label == ref_label else ""
        print(f"{label:<35} {rho:>10.4f} {tau:>10.4f} {max_delta:>10d} {top1:>20}")

    # Print full ranking comparison table for key configs
    print("\n" + "=" * 80)
    print("FULL RANKING TABLE (Global HQI under each weight config)")
    print("=" * 80)

    # Build merged table
    merged = results[ref_label][['model']].copy()
    merged['rank_default'] = range(1, len(merged) + 1)
    for w_a, w_d, w_w, label in WEIGHT_CONFIGS:
        r = results[label].set_index('model')['global_hqi']
        short = label.split("(")[0].strip()
        merged[short] = merged['model'].map(r).round(1)

    print(merged.to_string(index=False))

    # Per-model max HQI swing
    print("\n" + "=" * 80)
    print("PER-MODEL HQI SWING (max - min across all configs)")
    print("=" * 80)
    swing_data = {}
    for w_a, w_d, w_w, label in WEIGHT_CONFIGS:
        r = results[label].set_index('model')['global_hqi']
        for m in r.index:
            swing_data.setdefault(m, []).append(r[m])

    swings = []
    for m, vals in swing_data.items():
        swings.append({
            'model': m,
            'min_hqi': min(vals),
            'max_hqi': max(vals),
            'swing': max(vals) - min(vals),
        })
    swing_df = pd.DataFrame(swings).sort_values('swing', ascending=False)
    print(swing_df.to_string(index=False))


if __name__ == "__main__":
    main()
