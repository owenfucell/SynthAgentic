"""
R3 robustness check: do model rankings (Coverage and Global HQI) change if
the AST-derived complexity weighting is replaced with equal weights?

Computes Spearman rho between the default complexity-weighted aggregates and
the unweighted aggregates (golden_complexity := 1.0), and reports whether
tier assignments at the camera-ready boundaries (66 and 43 Global HQI) are
preserved.
"""

import sys, os
sys.path.insert(0, os.path.dirname(__file__))

import pandas as pd
import numpy as np
from scipy.stats import spearmanr, kendalltau
from load_data import load_combined
from compute_metrics import build_per_attempt, build_best_of_5, build_model_stats


def tier(hqi: float) -> int:
    if hqi >= 66:
        return 1
    if hqi >= 43:
        return 2
    return 3


def main():
    df = load_combined()
    df_attempt = build_per_attempt(df)
    df_best = build_best_of_5(df_attempt)

    weighted = build_model_stats(df_best)

    df_best_unw = df_best.copy()
    # Equal weighting: every task that has a complexity (i.e., is counted in
    # coverage / has a golden ref) contributes weight 1.0.
    df_best_unw.loc[df_best_unw['golden_complexity'].notna(), 'golden_complexity'] = 1.0
    unweighted = build_model_stats(df_best_unw)

    cols = ['model', 'coverage', 'global_hqi']
    merged = weighted[cols].merge(
        unweighted[cols], on='model', suffixes=('_w', '_u')
    )

    rho_cov, _ = spearmanr(merged['coverage_w'], merged['coverage_u'])
    rho_hqi, _ = spearmanr(merged['global_hqi_w'], merged['global_hqi_u'])
    tau_cov, _ = kendalltau(merged['coverage_w'], merged['coverage_u'])
    tau_hqi, _ = kendalltau(merged['global_hqi_w'], merged['global_hqi_u'])

    merged['tier_w'] = merged['global_hqi_w'].apply(tier)
    merged['tier_u'] = merged['global_hqi_u'].apply(tier)
    merged['tier_changed'] = merged['tier_w'] != merged['tier_u']

    n_tier_changed = int(merged['tier_changed'].sum())

    merged['rank_w'] = merged['global_hqi_w'].rank(ascending=False, method='min')
    merged['rank_u'] = merged['global_hqi_u'].rank(ascending=False, method='min')
    merged['rank_diff'] = (merged['rank_w'] - merged['rank_u']).abs()
    max_rank_disp = int(merged['rank_diff'].max())

    print(f"N models: {len(merged)}")
    print(f"Spearman rho (Coverage):   {rho_cov:.4f}")
    print(f"Spearman rho (Global HQI): {rho_hqi:.4f}")
    print(f"Kendall  tau (Coverage):   {tau_cov:.4f}")
    print(f"Kendall  tau (Global HQI): {tau_hqi:.4f}")
    print(f"Tier reassignments: {n_tier_changed}")
    print(f"Max rank displacement: {max_rank_disp}")
    print()
    print(merged[['model', 'global_hqi_w', 'global_hqi_u',
                  'rank_w', 'rank_u', 'tier_w', 'tier_u']]
          .sort_values('rank_w').to_string(index=False))


if __name__ == "__main__":
    main()
