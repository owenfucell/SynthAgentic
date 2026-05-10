"""
Metric computation on top of the merged eval DataFrame.

Key metrics
-----------
attempt_hqi          HQI for a single attempt (0-100, or NaN for no-reference tasks)
attempt_hqi_refonly  attempt_hqi masked to NaN for tasks without valid golden reference
has_valid_ref        task has positive golden_area AND golden_delay
best_hqi             Best attempt_hqi_refonly across iterations per (model, task_id);
                     stays NaN when the task has no valid reference (never enters Global HQI)
coverage             Complexity-weighted pass rate (tasks with golden_complexity)
global_hqi           Global HQI — complexity-weighted best-of-5 HQI (has_valid_ref tasks only)
pass_best_of_5       Per-model fraction of tasks passed in best-of-5

Terminology
-----------
  HQI             single-attempt score (0–100)
  Global HQI      complexity-weighted aggregate of task-level best-of-5 HQI
  Expected HQI    complexity-weighted per-attempt mean HQI  (exp_pivot heatmap)

n_ref is a task-level property (not model-dependent).
All models must share the same n_ref after build_model_stats() — enforced by assert.

Usage
-----
    from compute_metrics import build_all_metrics
    stats_df, verif_pivot, exp_pivot, per_attempt = build_all_metrics()
"""

import pandas as pd
import numpy as np

from load_data import load_combined

W_AREA  = 0.5
W_DELAY = 0.5
W_WARN  = 0.1


def calc_attempt_hqi(row: pd.Series) -> float:
    """
    Single-attempt HQI score.

    Returns
    -------
    0.0   — attempt failed (syntax / synth / simulation gate)
    NaN   — attempt passed but golden reference is unavailable;
            this task is excluded from the Global HQI denominator
    float — score in (0, 100] when passed and reference exists
    """
    # Gate 1: all three quality checks must pass
    if not (row.get('syntax_ok', False)
            and row.get('synth_ok', False)
            and row['simulation_pass']):
        return 0.0

    ga, gd = row['golden_area'], row['golden_delay']

    # Gate 2: no reference → not a model failure, but can't score
    if pd.isna(ga) or ga <= 0 or pd.isna(gd) or gd <= 0:
        return np.nan

    ae = row.get('area_est', 0)
    de = row.get('delay_est', 0)
    # Gate 3: nangate45 synthesis timed out (NaN) for this model design → score as 0
    if pd.isna(ae) or pd.isna(de):
        return 0.0

    warn_abs    = 0 if pd.isna(row.get('warning_count', np.nan)) else row['warning_count']
    warn_golden = 0 if pd.isna(row.get('golden_warning', np.nan)) else row['golden_warning']
    warn_delta  = max(0, warn_abs - warn_golden)   # excess warnings above baseline
    cost = W_AREA * (ae / ga) + W_DELAY * (de / gd) + W_WARN * warn_delta
    return float(min(100.0 / cost, 100.0)) if cost > 0 else 0.0


def build_per_attempt(df: pd.DataFrame) -> pd.DataFrame:
    """
    Attach HQI scores to every row.

    Adds columns:
      has_valid_ref        — task has usable golden_area > 0 AND golden_delay > 0
      attempt_hqi          — raw HQI (0.0 for failed attempts, NaN when no reference)
      attempt_hqi_refonly  — attempt_hqi masked to NaN for no-reference tasks;
                             safe to aggregate without leaking 0 into Global HQI denominator
    """
    df = df.copy()
    df['has_valid_ref'] = (
        df['golden_area'].notna() & (df['golden_area'] > 0) &
        df['golden_delay'].notna() & (df['golden_delay'] > 0)
    )
    df['attempt_hqi'] = df.apply(calc_attempt_hqi, axis=1)
    # Only expose HQI values for tasks that have a usable golden reference.
    # This prevents max() in build_best_of_5 from turning NaN → 0 via failed
    # attempts on no-reference tasks, which would silently pull them into Global HQI.
    df['attempt_hqi_refonly'] = df['attempt_hqi'].where(df['has_valid_ref'], other=np.nan)
    return df


def build_best_of_5(df: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregate across iterations -> best-of-5 per (model, task_id).
    Returns DataFrame with columns:
        model, task_id, best_sim_pass, best_hqi, has_valid_ref,
        golden_complexity, category
    """
    agg = df.groupby(['model', 'task_id'], sort=False).agg(
        best_sim_pass     = ('simulation_pass',      'any'),
        best_hqi          = ('attempt_hqi_refonly',  'max'),   # stays NaN for no-ref tasks
        has_valid_ref     = ('has_valid_ref',         'first'),
        golden_complexity = ('golden_complexity',     'first'),
        category          = ('category',              'first'),
    ).reset_index()
    return agg


def build_model_stats(best5: pd.DataFrame) -> pd.DataFrame:
    """
    Per-model summary.

    coverage        complexity-weighted pass rate; denominator = all tasks with complexity
    global_hqi      Global HQI — complexity-weighted best-of-5 HQI; denominator = has_valid_ref tasks only
    pass_best_of_5  fraction of tasks passed in best-of-5 (binary)
    n_tasks         total tasks evaluated per model
    n_ref           tasks with valid golden reference (must be identical across all models)
    """
    total_cap = (best5.drop_duplicates('task_id')
                      .dropna(subset=['golden_complexity'])['golden_complexity'].sum())

    records = []
    for model, grp in best5.groupby('model'):
        # Coverage: complexity-weighted pass rate (tasks with known complexity only)
        grp_cap    = grp.dropna(subset=['golden_complexity'])
        passed_cap = grp_cap[grp_cap['best_sim_pass']]
        coverage   = (passed_cap['golden_complexity'].sum() / total_cap * 100.0
                      if total_cap > 0 else 0.0)

        # Global HQI: use has_valid_ref flag (task-level property, not NaN-dependent)
        grp_ref = grp[grp['has_valid_ref'] & grp['golden_complexity'].notna()]
        ref_cap = grp_ref['golden_complexity'].sum()
        # best_hqi is NaN only when all 5 attempts failed on a ref task → score 0
        global_hqi = ((grp_ref['best_hqi'].fillna(0.0) * grp_ref['golden_complexity']).sum() / ref_cap
                      if ref_cap > 0 else 0.0)

        records.append({
            'model':          model,
            'coverage':       round(coverage, 2),
            'global_hqi':     round(global_hqi, 2),
            'pass_best_of_5': round(grp['best_sim_pass'].mean() * 100.0, 2),
            'n_tasks':        len(grp),
            'n_ref':          int(grp_ref.shape[0]),
        })

    stats_df = pd.DataFrame(records).sort_values('global_hqi', ascending=False).reset_index(drop=True)

    # n_ref is a task-level property — must be identical for all models
    assert stats_df['n_ref'].nunique() == 1, (
        f"n_ref varies across models: {stats_df['n_ref'].value_counts().to_dict()}"
    )
    print(f"[build_model_stats] n_ref={stats_df['n_ref'].iloc[0]} "
          f"(valid-reference tasks contributing to Global HQI)")
    return stats_df


def build_category_pivot(df: pd.DataFrame, value_col: str,
                         model_order=None) -> pd.DataFrame:
    """
    Pivot table: category (rows) × model (columns), mean of value_col.

    Parameters
    ----------
    df          : per_attempt or best5 DataFrame
    value_col   : column to aggregate ('attempt_hqi_refonly' or 'best_hqi')
    model_order : list of model keys; controls column ordering if provided
    """
    plot_data = df.dropna(subset=['category', value_col])
    pivot = plot_data.pivot_table(
        index='category', columns='model',
        values=value_col, aggfunc='mean'
    )
    cat_order = pivot.mean(axis=1).sort_values(ascending=False).index
    if model_order is None:
        col_order = pivot.mean(axis=0).sort_values(ascending=False).index
    else:
        col_order = [m for m in model_order if m in pivot.columns]
    return pivot.loc[cat_order, col_order]


def build_all_metrics(df: pd.DataFrame | None = None):
    """
    Top-level entry point.

    Returns
    -------
    stats_df        per-model summary (coverage, global_hqi, pass_best_of_5, n_ref …)
    verif_pivot     category × model pivot of best-of-5 HQI  (best_hqi)
    exp_pivot       category × model pivot of per-attempt HQI (attempt_hqi_refonly)
    per_attempt     row-level DataFrame with attempt_hqi / attempt_hqi_refonly
    """
    if df is None:
        df = load_combined()

    per_attempt = build_per_attempt(df)
    best5       = build_best_of_5(per_attempt)
    stats_df    = build_model_stats(best5)

    model_order   = stats_df['model'].tolist()
    verif_pivot   = build_category_pivot(best5,       'best_hqi',         model_order)
    exp_pivot     = build_category_pivot(per_attempt, 'attempt_hqi_refonly', model_order)

    print(f"[compute_metrics] {len(stats_df)} models | "
          f"verif pivot {verif_pivot.shape[0]}x{verif_pivot.shape[1]} | "
          f"exp pivot {exp_pivot.shape[0]}x{exp_pivot.shape[1]}")
    return stats_df, verif_pivot, exp_pivot, per_attempt


if __name__ == "__main__":
    stats, verif_pivot, exp_pivot, per_attempt = build_all_metrics()
    print("\nTop-10 models by Global HQI:")
    print(stats.head(10).to_string(index=False))
    print("\nVerification pivot (head):")
    print(verif_pivot.iloc[:, :5])
