"""
Master runner — executes the full analysis pipeline in order.

Usage:
    conda run -n graph python run_all.py
    conda run -n graph python run_all.py --skip-inference
    conda run -n graph python run_all.py --skip-eval

Steps
-----
1. Load data (eval_results + baseline + all.csv)
2. Compute metrics (HQI, coverage, Global HQI, category pivot)
3. Save metrics summary CSV
4. Plot evaluation figures   (plot_eval.py)
5. Plot inference dashboard  (plot_inference.py)

All outputs land in scripts/output/.
"""

import argparse
import sys
import time
import pandas as pd
from pathlib import Path

# Make sure sibling scripts are importable
sys.path.insert(0, str(Path(__file__).parent))

from config import OUTPUT_DIR
from load_data import load_combined, load_all_csv
from compute_metrics import build_all_metrics
from plot_eval import plot_category_heatmap, plot_scatter_coverage_gpa
from plot_inference import plot_dashboard
from plot_scaling import plot_scaling


def main():
    parser = argparse.ArgumentParser(description='Run full analysis pipeline')
    parser.add_argument('--skip-inference', action='store_true',
                        help='Skip inference dashboard (plot_inference)')
    parser.add_argument('--skip-eval', action='store_true',
                        help='Skip eval figures (plot_eval)')
    parser.add_argument('--no-scatter', action='store_true',
                        help='Skip scatter plot within eval figures')
    args = parser.parse_args()

    t0 = time.time()
    print("=" * 60)
    print("  GLSVLSI Analysis Pipeline")
    print("=" * 60)

    # ── Step 1: Load eval data ────────────────────────────────────────────────
    print("\n[1/5] Loading eval data ...")
    df = load_combined()

    # ── Step 2: Compute metrics ───────────────────────────────────────────────
    print("\n[2/5] Computing metrics ...")
    stats_df, verif_pivot, exp_pivot, per_attempt = build_all_metrics(df)

    # ── Step 3: Save CSV summaries ────────────────────────────────────────────
    print("\n[3/5] Saving metric summaries ...")
    stats_out = OUTPUT_DIR / 'model_stats_summary.csv'
    stats_df.to_csv(stats_out, index=False)
    print(f"  -> {stats_out}")

    verif_out = OUTPUT_DIR / 'category_best5_hqi_pivot.csv'
    verif_pivot.to_csv(verif_out)
    print(f"  -> {verif_out}")

    exp_out = OUTPUT_DIR / 'category_expected_hqi_pivot.csv'
    exp_pivot.to_csv(exp_out)
    print(f"  -> {exp_out}")

    # ── Step 4: Eval figures ──────────────────────────────────────────────────
    if not args.skip_eval:
        print("\n[4/5] Plotting evaluation figures ...")
        plot_category_heatmap(
            verif_pivot,
            title_suffix='Verification Performance',
            cbar_label='Best-of-5 HQI (0-100)',
            out_name='fig_category_heatmap_best5.pdf',
        )
        plot_category_heatmap(
            exp_pivot,
            title_suffix='Expected Performance',
            cbar_label='Expected HQI per Attempt (0-100)',
            out_name='fig_category_heatmap_perattempt.pdf',
        )
        if not args.no_scatter:
            plot_scatter_coverage_gpa(stats_df)
    else:
        print("\n[4/5] Skipping eval figures (--skip-eval).")

    # ── Step 5: Inference dashboard ───────────────────────────────────────────
    if not args.skip_inference:
        print("\n[5/5] Plotting inference dashboard ...")
        df_inf = load_all_csv()
        plot_dashboard(df_inf)
    else:
        print("\n[5/5] Skipping inference dashboard (--skip-inference).")

    # ── Step 6: Main capability scatter (plot_scaling.py) ────────────────────
    if not args.skip_eval:
        print("\n[6/6] Plotting main capability scatter (fig_coverage_vs_gpa.pdf) ...")
        std_path = OUTPUT_DIR / 'per_iter_std.csv'
        std_df = pd.read_csv(std_path) if std_path.exists() else None
        plot_scaling(stats_df, str(OUTPUT_DIR / 'fig_coverage_vs_gpa.pdf'), std_df=std_df)
    else:
        print("\n[6/6] Skipping main scatter (--skip-eval).")

    elapsed = time.time() - t0
    print(f"\nDone in {elapsed:.1f}s. Outputs in: {OUTPUT_DIR}")


if __name__ == '__main__':
    main()
