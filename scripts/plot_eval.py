"""
Evaluation figures:
  1. fig_category_heatmap_best5.pdf      -- Best-of-5 HQI by category x model
  2. fig_category_heatmap_perattempt.pdf -- Per-attempt expected HQI by category x model
  3. fig_coverage_vs_gpa_simple.pdf      -- Coverage (x) vs GPA (y) scatter per model

Run:
    conda run -n graph python plot_eval.py
    conda run -n graph python plot_eval.py --no-scatter
"""

import argparse
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.lines as mlines
import seaborn as sns
import pandas as pd

try:
    from adjustText import adjust_text
    HAS_ADJUST_TEXT = True
except ImportError:
    HAS_ADJUST_TEXT = False

from config import OUTPUT_DIR, get_model_style
from load_data import load_combined
from compute_metrics import build_all_metrics

# ── Font setup ────────────────────────────────────────────────────────────────
plt.rcParams['font.family']      = 'serif'
plt.rcParams['font.serif']       = ['Nimbus Roman', 'FreeSerif', 'DejaVu Serif']
plt.rcParams['axes.unicode_minus'] = False
sns.set_theme(style="white", font_scale=1.1,
              rc={"font.family": "serif",
                  "font.serif": ["Nimbus Roman", "FreeSerif", "DejaVu Serif"]})


# ── Helper ────────────────────────────────────────────────────────────────────
def _display_name(model_key: str) -> str:
    return get_model_style(model_key)[3].replace('\n', ' ')


# ── Figure 1 & 2: Category Heatmaps ──────────────────────────────────────────
def plot_category_heatmap(pivot_df: pd.DataFrame, title_suffix: str,
                          cbar_label: str, out_name: str):
    """
    Draw a wide (double-column) category x model heatmap.

    pivot_df : category (index) × model (columns), values = mean HQI
    """
    # Convert internal model keys to display names
    pivot_display = pivot_df.copy()
    pivot_display.columns = [_display_name(m) for m in pivot_df.columns]

    fig, ax = plt.subplots(figsize=(24, 6))
    sns.heatmap(
        pivot_display,
        annot=True,
        fmt=".0f",
        cmap="Spectral",
        vmin=0, vmax=100,
        linewidths=2.5,
        linecolor='white',
        cbar_kws={'label': cbar_label, 'shrink': 0.85, 'pad': 0.015},
        annot_kws={'size': 12, 'fontweight': 'bold'},
        ax=ax,
    )

    x_label_suffix = title_suffix or 'Verification Performance'
    ax.set_xlabel(f'AI Models (Ranked by Overall {x_label_suffix} →)',
                  fontsize=15, fontweight='bold', labelpad=15)
    ax.set_ylabel('Hardware Categories\n(Ranked by Accuracy ↓)',
                  fontsize=15, fontweight='bold', labelpad=15)
    plt.xticks(rotation=35, ha='right', fontsize=12, fontweight='bold')
    plt.yticks(rotation=0, fontsize=12, fontweight='bold')

    plt.tight_layout()
    out = OUTPUT_DIR / out_name
    plt.savefig(out, dpi=600, bbox_inches='tight')
    plt.close()
    print(f"[plot_eval] saved {out}")


# ── Figure 3: Coverage vs Global HQI Scatter ─────────────────────────────────
def plot_scatter_coverage_gpa(stats_df: pd.DataFrame):
    """
    X: coverage (complexity-weighted pass rate %)
    Y: global_hqi (complexity-weighted best-of-5 HQI)
    """
    from config import MODEL_STYLE_MAP

    # Add golden baseline reference point
    rows = list(stats_df.itertuples(index=False))

    fig, ax = plt.subplots(figsize=(16, 12))
    sns.set_style("whitegrid")

    # Background grade bands
    grade_bands = [(90, '#2ecc71'), (80, '#f1c40f'),
                   (70, '#e67e22'), (60, '#e74c3c'), (0, '#c0392b')]
    for y_start, color in grade_bands:
        y_end = y_start + 10 if y_start < 90 else 105
        ax.axhspan(y_start, y_end, color=color, alpha=0.12, zorder=0)

    texts = []
    for row in rows:
        color, size, marker, display = get_model_style(row.model)
        ax.scatter(row.coverage, row.global_hqi,
                   color=color, s=size, marker=marker,
                   edgecolor='black', linewidth=1.5, zorder=5)
        t = ax.text(row.coverage, row.global_hqi, display, fontsize=11,
                    fontweight='bold', color=color,
                    bbox=dict(facecolor='white', alpha=0.7,
                              edgecolor='none', boxstyle='round,pad=0.1'))
        texts.append(t)

    # Add golden baseline
    ax.scatter(100, 100, color='black', s=800, marker='*',
               edgecolor='gold', linewidth=2, zorder=6)
    t = ax.text(100, 100, 'Human Expert', fontsize=11,
                fontweight='bold', color='black',
                bbox=dict(facecolor='white', alpha=0.7,
                          edgecolor='none', boxstyle='round,pad=0.1'))
    texts.append(t)

    if HAS_ADJUST_TEXT:
        adjust_text(texts, ax=ax,
                    arrowprops=dict(arrowstyle='->', color='gray', lw=1, alpha=0.6))

    ax.set_xlabel('Verification Coverage (Complexity-Weighted Pass Rate %)',
                  fontsize=14, fontweight='bold')
    ax.set_ylabel('Global HQI (Complexity-Weighted Best-of-5 HQI)',
                  fontsize=14, fontweight='bold')

    x_min = stats_df['coverage'].min() - 5
    ax.set_xlim(x_min, 112)
    ax.set_ylim(0, 105)

    legend_elements = [
        mlines.Line2D([0], [0], marker='o', color='w', label='Closed Source',
                      markerfacecolor='#4a0082', markersize=12),
        mlines.Line2D([0], [0], marker='s', color='w', label='Open Source',
                      markerfacecolor='#008080', markersize=12),
        mlines.Line2D([0], [0], marker='*', color='w', label='Human Expert',
                      markerfacecolor='black', markersize=15, markeredgecolor='gold'),
    ]
    ax.legend(handles=legend_elements, loc='lower right', fontsize=13,
              title='Model Lineage', title_fontsize=14)

    plt.tight_layout()
    out = OUTPUT_DIR / 'fig_coverage_vs_gpa_simple.pdf'
    plt.savefig(out, dpi=600, bbox_inches='tight')
    plt.close()
    print(f"[plot_eval] saved {out}")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-scatter', action='store_true',
                        help='Skip scatter plot (faster if only heatmaps needed)')
    args = parser.parse_args()

    df = load_combined()
    stats_df, verif_pivot, exp_pivot, per_attempt = build_all_metrics(df)

    # Heatmap 1: best-of-5 HQI per category × model
    plot_category_heatmap(
        verif_pivot,
        title_suffix='Verification Performance',
        cbar_label='Best-of-5 HQI (0-100)',
        out_name='fig_category_heatmap_best5.pdf',
    )

    # Heatmap 2: per-attempt expected HQI (reference tasks only)
    plot_category_heatmap(
        exp_pivot,
        title_suffix='Expected Performance',
        cbar_label='Expected HQI per Attempt (0-100)',
        out_name='fig_category_heatmap_perattempt.pdf',
    )

    if not args.no_scatter:
        plot_scatter_coverage_gpa(stats_df)


if __name__ == '__main__':
    main()
