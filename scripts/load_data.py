"""
Data loading utilities.

Functions
---------
load_manifest()       -> pd.DataFrame   canonical task list (task_manifest.csv)
load_baseline()       -> pd.DataFrame   golden reference metrics
load_eval_results()   -> pd.DataFrame   all LLM eval CSVs (eval_results/)
load_all_csv()        -> pd.DataFrame   LLM inference log (all.csv)
load_combined()       -> pd.DataFrame   eval_results merged with baseline golden metrics + category
"""

import glob
import re
import pandas as pd
from pathlib import Path

from config import (
    BASELINE_CSV, MANIFEST_CSV, EVAL_DIR, ALL_CSV,
    SLUG_TO_KEY, get_model_style,
    TECH_ABLATION_CSV,
)

_FN_RE = re.compile(r"(.+)_iter(\d+)_eval\.csv")


def load_manifest() -> pd.DataFrame:
    """
    Load task_manifest.csv — the single source of truth for task identity.

    Columns: task_id, source, eval_row, category
    Run scripts/build_manifest.py to regenerate if the task list changes.
    """
    if not MANIFEST_CSV.exists():
        raise FileNotFoundError(
            f"task_manifest.csv not found at {MANIFEST_CSV}. "
            "Run: conda run -n graph python scripts/build_manifest.py"
        )
    return pd.read_csv(MANIFEST_CSV)


def load_baseline() -> pd.DataFrame:
    """
    Load baseline.csv (ground-truth metrics for each task).
    Category is joined from task_manifest.csv (not derived from row numbers).
    """
    df = pd.read_csv(BASELINE_CSV)
    manifest = load_manifest()[['task_id', 'eval_row', 'category']]
    df = df.merge(manifest, on='task_id', how='left')
    return df


def _load_eval_dir(folder: Path, all_dfs: list):
    """Scan a directory for *_iter*_eval.csv files and append to all_dfs."""
    for f in sorted(glob.glob(str(folder / "*_iter*_eval.csv"))):
        m = _FN_RE.match(Path(f).name)
        if not m:
            continue
        model_key, iter_num = m.group(1), int(m.group(2))
        try:
            df = pd.read_csv(f, dtype={'simulation_pass': str})
        except Exception as e:
            print(f"  [WARN] failed to read {f}: {e}")
            continue

        # Normalise simulation_pass to bool
        df['simulation_pass'] = df['simulation_pass'].str.strip().str.lower().isin(
            ('true', '1', 'yes')
        )

        needed = ['task_id', 'source', 'simulation_pass', 'area_est', 'delay_est',
                  'warning_count', 'syntax_ok', 'synth_ok']
        df_sub = df[[c for c in needed if c in df.columns]].copy()
        df_sub['model']    = model_key
        df_sub['iter_num'] = iter_num
        all_dfs.append(df_sub)


def load_eval_results() -> pd.DataFrame:
    """
    Load all evaluation CSVs from eval_results/.
    Returns a flat DataFrame with columns:
      task_id, source, simulation_pass, area_est, delay_est,
      warning_count, syntax_ok, synth_ok, model, iter_num
    """
    all_dfs: list = []

    if EVAL_DIR.exists():
        _load_eval_dir(EVAL_DIR, all_dfs)

    if not all_dfs:
        raise FileNotFoundError(
            f"No eval CSV files found under {EVAL_DIR}"
        )

    combined = pd.concat(all_dfs, ignore_index=True)
    print(f"[load_eval_results] {len(combined):,} rows from "
          f"{combined['model'].nunique()} models x "
          f"{combined['iter_num'].nunique()} iters")
    return combined


def load_all_csv() -> pd.DataFrame:
    """
    Load all.csv (LLM inference log from OpenRouter).
    Adds columns:
      internal_key   internal model key (matching MODEL_STYLE_MAP)
      model_display  human-readable display name
      model_color    hex colour for the model
    """
    df = pd.read_csv(ALL_CSV)

    df['internal_key'] = df['model_permaslug'].map(
        lambda s: SLUG_TO_KEY.get(str(s), str(s).split('/')[-1])
    )
    df['model_display'] = df['internal_key'].apply(
        lambda k: get_model_style(k)[3].replace('\n', ' ')
    )
    df['model_color'] = df['internal_key'].apply(lambda k: get_model_style(k)[0])

    print(f"[load_all_csv] {len(df):,} inference records, "
          f"{df['internal_key'].nunique()} models")
    return df


def load_combined() -> pd.DataFrame:
    """
    Merge eval results with baseline golden metrics and category labels.
    Category comes from task_manifest.csv (joined by task_id, not row number).
    Tasks missing from baseline.csv retain NaN for all golden_* columns — no imputation.

    Nangate45 baseline (primary scoring metric):
      - golden_area / golden_delay come from ng45_area_est / ng45_delay_est in
        golden_reference.csv (populated by scripts/resynth_golden_nangate45.py).
        Falls back to generic area_est / delay_est if ng45 columns are absent.
      - Model design area_est / delay_est come from nangate45_area_est /
        nangate45_delay_est in tech_ablation_results.csv (populated by
        scripts/tech_ablation.py).  For synth_ok=False rows (not in ablation),
        the original generic area_est / delay_est are preserved (Gate 1 in
        calc_attempt_hqi returns 0 anyway, so the value is never used for scoring).

    Returns a DataFrame ready for metric computation.
    """
    manifest = load_manifest()[['task_id', 'category']]

    baseline = pd.read_csv(BASELINE_CSV)

    # ── Golden area / delay: prefer nangate45, fall back to generic ────────────
    golden = baseline[['task_id', 'raw_complexity', 'area_est',
                        'delay_est', 'warning_count']].copy()
    if 'ng45_area_est' in baseline.columns:
        # Tasks where nangate45 synthesized successfully (area > 0)
        ng45_ok = baseline['ng45_area_est'].notna() & (baseline['ng45_area_est'] > 0)
        golden.loc[ng45_ok, 'area_est']  = baseline.loc[ng45_ok, 'ng45_area_est']
        golden.loc[ng45_ok, 'delay_est'] = baseline.loc[ng45_ok, 'ng45_delay_est']
        # Tasks where nangate45 was attempted but failed (area=0 or timeout=None)
        # → set to 0 so Gate 2 in calc_attempt_hqi excludes them from Global HQI.
        ng45_ran   = baseline['ng45_area_est'].notna()
        ng45_failed = ng45_ran & ~ng45_ok
        golden.loc[ng45_failed, 'area_est']  = 0.0
        golden.loc[ng45_failed, 'delay_est'] = 0.0
        n_ng45 = int(ng45_ok.sum())
        print(f"[load_combined] nangate45 golden: {n_ng45} tasks use ng45 area/delay "
              f"({int(ng45_failed.sum())} failed, "
              f"{int((~ng45_ran).sum())} no ng45 data → generic fallback)")
    else:
        print("[load_combined] ng45_area_est not in golden_reference.csv — "
              "using generic area/delay. Run scripts/resynth_golden_nangate45.py first.")

    golden.columns = ['task_id', 'golden_complexity', 'golden_area',
                      'golden_delay', 'golden_warning']

    evals = load_eval_results()
    merged = evals.merge(golden, on='task_id', how='left')
    # Category always from manifest (by task_id) — never from row numbers
    merged = merged.merge(manifest, on='task_id', how='left')

    # ── Model area / delay: replace with nangate45 for synth_ok=True rows ──────
    if TECH_ABLATION_CSV.exists():
        ablation = pd.read_csv(TECH_ABLATION_CSV,
                               usecols=['model_iter', 'task_id',
                                        'nangate45_area_est', 'nangate45_delay_est'])
        # model_iter format: "{model}_iter{N}_eval"  (e.g. claude35sonnet_iter1_eval)
        parsed = ablation['model_iter'].str.extract(r'^(.+)_iter(\d+)_eval$')
        ablation = ablation.copy()
        ablation['model']    = parsed[0]
        ablation['iter_num'] = parsed[1].astype(float).astype('Int64')
        ablation['_in_ablation'] = True
        ng45_cols = ablation[['model', 'iter_num', 'task_id',
                               'nangate45_area_est', 'nangate45_delay_est',
                               '_in_ablation']]
        merged = merged.merge(ng45_cols, on=['model', 'iter_num', 'task_id'], how='left')

        # For rows that were synthesized in the ablation: use nangate45 area/delay.
        # This includes designs where nangate45 returned 0 (area=0 → HQI=0 via cost=0)
        # and where it timed out (NaN → caught by NaN guard in calc_attempt_hqi → 0).
        in_abl = merged['_in_ablation'] == True
        merged.loc[in_abl, 'area_est']  = merged.loc[in_abl, 'nangate45_area_est']
        merged.loc[in_abl, 'delay_est'] = merged.loc[in_abl, 'nangate45_delay_est']
        merged.drop(columns=['nangate45_area_est', 'nangate45_delay_est',
                              '_in_ablation'], inplace=True)
        n_replaced = int(in_abl.sum())
        print(f"[load_combined] nangate45 model: replaced area/delay for "
              f"{n_replaced:,} synth_ok=True rows from tech_ablation_results.csv")
    else:
        print(f"[load_combined] {TECH_ABLATION_CSV} not found — "
              "using generic area/delay for model designs. "
              "Run scripts/tech_ablation.py first.")

    # No imputation: missing golden_* stays NaN.
    # calc_attempt_hqi returns NaN (not 0) for tasks without reference.
    return merged


if __name__ == "__main__":
    df = load_combined()
    print(df.dtypes)
    print(df.head(3))
