"""
Generate fig_coverage_vs_gpa.pdf — main capability scatter plot.

X-axis: Verification Coverage (Best-of-5 complexity-weighted pass rate)
Y-axis: Global HQI (complexity-weighted best-of-5 HQI, reference-backed tasks only)

Features:
  - Grade-band colour backgrounds (A/B/C/D)
  - Inset zoom for dense middle-tier cluster
  - Per-company legend
  - Automatic label positioning via adjustText

Run:
    conda run -n graph python scripts/plot_scaling.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.lines as mlines
import matplotlib.patches as mpatches
import seaborn as sns
import pandas as pd
from adjustText import adjust_text

from config import OUTPUT_DIR, get_model_style
from load_data import load_combined
from compute_metrics import build_all_metrics

# ── Font setup (sans-serif) ───────────────────────────────────────────────
plt.rcParams['font.family']        = 'sans-serif'
plt.rcParams['font.sans-serif']    = ['DejaVu Sans', 'Helvetica', 'Arial']
plt.rcParams['axes.unicode_minus'] = False

# ── Grade band definitions ────────────────────────────────────────────────
# (y_lo, y_hi, facecolor, label, label_x)
GRADE_BANDS = [
    (80,  105, '#b8f0b8', 'A Grade (Expert Level)',  58),
    (60,   80, '#f5eab8', 'B Grade (Senior Level)',  58),
    (40,   60, '#fddcb8', 'C Grade (Junior Level)',  22),
    (10,   40, '#fcc8c8', 'D Grade (Passable)',      22),
]

# Models to label only in the inset (skip on main plot)
INSET_ONLY = {
    'GPT-4o', 'Gemini-2.5-Pro', 'GPT-4.1', 'Kimi-K2.5', 'Qwen3.5-Plus',
    'LLaMA-4-Maverick', 'GPT-5', 'GLM-5', 'MiniMax-M2.5', 'DeepSeek-V3.2',
    'GPT-OSS-120B', 'Qwen3.5-397B-OSS', 'Doubao-Seed16', 'Grok-4.1-Fast',
    'Gemini-2.5-Flash', 'GPT-5-Mini',
}


def plot_scaling(stats_df: pd.DataFrame, out_path: str,
                 std_df: pd.DataFrame | None = None):
    golden_row = pd.DataFrame([{
        'model':    'Golden Baseline (Expert Human)',
        'coverage': 100.0,
        'global_hqi': 100.0,
    }])
    plot_df = pd.concat([stats_df[['model', 'coverage', 'global_hqi']], golden_row],
                        ignore_index=True)

    plot_df['color']   = plot_df['model'].apply(lambda x: get_model_style(x)[0])
    plot_df['size']    = plot_df['model'].apply(lambda x: get_model_style(x)[1])
    plot_df['marker']  = plot_df['model'].apply(lambda x: get_model_style(x)[2])
    plot_df['display'] = plot_df['model'].apply(lambda x: get_model_style(x)[3])

    # ── Canvas ─────────────────────────────────────────────────────────────
    fig, ax = plt.subplots(figsize=(22, 9))
    sns.set_style("whitegrid")

    # ── Grade-band backgrounds ─────────────────────────────────────────────
    min_x = max(0, plot_df['coverage'].min() - 5)
    for y_lo, y_hi, color, label, label_x in GRADE_BANDS:
        ax.axhspan(y_lo, y_hi, facecolor=color, alpha=0.35, zorder=0)
        if y_lo > 10:
            ax.axhline(y_lo, color='#b0b0b0', linestyle='--', linewidth=1.2,
                       alpha=0.6, zorder=1)

    # ── Inset zoom ─────────────────────────────────────────────────────────
    X_MIN_INS, X_MAX_INS = 44, 74
    Y_MIN_INS, Y_MAX_INS = 44, 70

    axins = ax.inset_axes([0.08, 0.53, 0.36, 0.44])
    axins.set_facecolor('#ffffff')
    axins.grid(True, linestyle='--', alpha=0.6)
    axins.set_xlim(X_MIN_INS, X_MAX_INS)
    axins.set_ylim(Y_MIN_INS, Y_MAX_INS)
    axins.tick_params(labelsize=16)
    axins.set_title('Zoom-in: Dense Middle Tier', fontsize=14,
                     fontweight='bold', color='#555555', pad=6)

    # ── Scatter points (both axes) ─────────────────────────────────────────
    main_texts = []
    inset_texts = []

    for _, row in plot_df.iterrows():
        in_inset  = (X_MIN_INS <= row['coverage'] <= X_MAX_INS and
                     Y_MIN_INS <= row['global_hqi'] <= Y_MAX_INS)
        is_golden = 'Golden' in row['model']
        display_name = row['display'].replace('\n', ' ')

        edge_c = 'gold' if is_golden else 'black'
        lw     = 2     if is_golden else 1.5
        z_ord  = 10    if is_golden else 5

        # Main scatter
        ax.scatter(row['coverage'], row['global_hqi'],
                   color=row['color'], s=row['size'],
                   marker=row['marker'], edgecolor=edge_c,
                   linewidth=lw, zorder=z_ord)

        # Main labels (skip models shown only in inset)
        if display_name not in INSET_ONLY:
            if is_golden:
                # Place golden label directly on the star, no adjustText
                ax.text(row['coverage'], row['global_hqi'] - 3.5,
                        'Golden Baseline\n(Human Expert)',
                        fontsize=13, ha='center', va='top',
                        color='black',
                        bbox=dict(facecolor='white', alpha=0.88,
                                  edgecolor='black', linewidth=1.0,
                                  boxstyle='round,pad=0.15'),
                        zorder=11)
            else:
                txt = ax.text(row['coverage'], row['global_hqi'],
                              row['display'],
                              fontsize=14, ha='center', va='center',
                              color='black',
                              bbox=dict(facecolor='white', alpha=0.82,
                                        edgecolor=row['color'],
                                        linewidth=0.8,
                                        boxstyle='round,pad=0.12'),
                              zorder=7)
                main_texts.append(txt)

        # Inset scatter
        axins.scatter(row['coverage'], row['global_hqi'],
                      color=row['color'], s=row['size'],
                      marker=row['marker'], edgecolor=edge_c,
                      linewidth=lw, zorder=z_ord)

        # Inset labels
        if in_inset:
            txt_ins = axins.text(row['coverage'], row['global_hqi'],
                                row['display'],
                                fontsize=12, ha='center', va='center',
                                color='black',
                                bbox=dict(facecolor='white', alpha=0.88,
                                          edgecolor=row['color'],
                                          boxstyle='round,pad=0.08'),
                                zorder=12)
            inset_texts.append(txt_ins)

    # ── Auto-adjust labels ─────────────────────────────────────────────────
    adjust_text(main_texts, ax=ax,
                arrowprops=dict(arrowstyle='-', color='gray', lw=0.8, alpha=0.5),
                expand=(1.4, 1.6), force_text=(0.8, 1.0), force_points=(1.5, 1.5),
                ensure_inside_axes=True, max_move=15)

    adjust_text(inset_texts, ax=axins,
                arrowprops=dict(arrowstyle='-', color='gray', lw=0.7, alpha=0.5),
                expand=(1.6, 1.8), force_text=(1.2, 1.5), force_points=(1.5, 1.5),
                ensure_inside_axes=True, max_move=20)

    # ── Error bars ────────────────────────────────────────────────────────
    if std_df is not None:
        std_map = std_df.set_index('model')[['cov_std', 'gpa_std']].to_dict('index')
        for _, row in plot_df.iterrows():
            if 'Golden' in row['model']:
                continue
            s = std_map.get(row['model'])
            if s is None:
                continue
            for axes in (ax, axins):
                axes.errorbar(row['coverage'], row['global_hqi'],
                              xerr=s['cov_std'], yerr=s['gpa_std'],
                              fmt='none', color=row['color'],
                              alpha=0.35, capsize=3, capthick=1,
                              elinewidth=1.2, zorder=4)

    # Inset zoom connector
    ax.indicate_inset_zoom(axins, edgecolor="gray", linewidth=1.5,
                           alpha=0.3, linestyle="--")

    ax.axvline(100, color='gray', linestyle='--', linewidth=2, zorder=1)

    # ── Axis labels ─────────────────────────────────────────────────────
    ax.set_xlabel(
        'Hardware Verification Coverage (Best-of-5, N=202)\n'
        r'$\leftarrow$ Fewer Tasks Passed'
        '                            '
        r'More Complex Tasks Passed $\rightarrow$',
        fontsize=22, fontweight='bold', labelpad=15)
    ax.set_ylabel(
        'Global HQI (Best-of-5, N=176)\n'
        r'$\leftarrow$ Failures & Bloat'
        '   '
        r'Reliable & Efficient $\rightarrow$',
        fontsize=18, fontweight='bold', labelpad=15, y=0.42)

    ax.set_xlim(min_x, 108)
    ax.set_ylim(10, 105)

    # ── Legend ───────────────────────────────────────────────────────────
    legend_elements = [
        mlines.Line2D([0], [0], marker='*', color='w', label='Golden Baseline',
                      markerfacecolor='black', markersize=22, markeredgecolor='gold'),
        mlines.Line2D([], [], color='none', label=''),

        mlines.Line2D([0], [0], marker='s', color='w', label='Alibaba (Qwen)',
                      markerfacecolor='#ff8c00', markersize=16),
        mlines.Line2D([0], [0], marker='o', color='w', label='Anthropic (Claude)',
                      markerfacecolor='#4a0082', markersize=16),
        mlines.Line2D([0], [0], marker='s', color='w', label='ByteDance (Doubao)',
                      markerfacecolor='#32cd32', markersize=16),
        mlines.Line2D([0], [0], marker='s', color='w', label='DeepSeek',
                      markerfacecolor='#008080', markersize=16),
        mlines.Line2D([0], [0], marker='o', color='w', label='Google (Gemini)',
                      markerfacecolor='#8b0000', markersize=16),
        mlines.Line2D([0], [0], marker='s', color='w', label='Meta (LLaMA)',
                      markerfacecolor='#8a2be2', markersize=16),
        mlines.Line2D([0], [0], marker='s', color='w', label='MiniMax',
                      markerfacecolor='#ff00ff', markersize=16),
        mlines.Line2D([0], [0], marker='s', color='w', label='Mistral',
                      markerfacecolor='#ffc107', markersize=16),
        mlines.Line2D([0], [0], marker='s', color='w', label='MoonshotAI (Kimi)',
                      markerfacecolor='#00fa9a', markersize=16),
        mlines.Line2D([0], [0], marker='o', color='w', label='OpenAI (GPT)',
                      markerfacecolor='#4169e1', markersize=16),
        mlines.Line2D([0], [0], marker='o', color='w', label='xAI (Grok)',
                      markerfacecolor='#2f4f4f', markersize=16),
        mlines.Line2D([0], [0], marker='s', color='w', label='Zhipu (GLM)',
                      markerfacecolor='#228b22', markersize=16),

        mlines.Line2D([], [], color='none', label=''),
        mlines.Line2D([0], [0], marker='o', color='w', label='Proprietary',
                      markerfacecolor='gray', markersize=16, markeredgecolor='black'),
        mlines.Line2D([0], [0], marker='s', color='w', label='Open-Weight',
                      markerfacecolor='gray', markersize=16, markeredgecolor='black'),
    ]
    leg = ax.legend(handles=legend_elements, loc='lower right', bbox_to_anchor=(1, 0),
                    ncol=3, frameon=True, shadow=True, borderpad=1.0,
                    title="Model Lineage & License", title_fontsize=20,
                    prop={'size': 16})

    plt.tight_layout()
    plt.savefig(out_path, dpi=600, bbox_inches='tight')
    plt.close()
    print(f"[plot_scaling] saved {out_path}")


def main():
    df = load_combined()
    stats_df, _, _, _ = build_all_metrics(df)

    std_path = OUTPUT_DIR / 'per_iter_std.csv'
    std_df = pd.read_csv(std_path) if std_path.exists() else None

    out_path = str(OUTPUT_DIR / 'fig_coverage_vs_gpa.pdf')
    plot_scaling(stats_df, out_path, std_df=std_df)


if __name__ == '__main__':
    main()
