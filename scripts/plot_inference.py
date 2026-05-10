"""
5 separate inference figures from all.csv (one PDF per panel).

Figures
-------
fig_inference_throughput.pdf   -- Generation Throughput (output tokens / second)
fig_inference_ttft.pdf         -- Time-to-First-Token (TTFT)
fig_inference_verbosity.pdf    -- Verbosity & Output Length (completion tokens)
fig_inference_reasoning.pdf    -- Thinking vs Typing (reasoning token ratio)
fig_inference_cost.pdf         -- Economic Cost (average API cost per task)

Run:
    conda run -n graph python plot_inference.py
"""

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import seaborn as sns
import numpy as np
import pandas as pd

from config import OUTPUT_DIR, INFERENCE_EXCLUDE, get_model_style
from load_data import load_all_csv

# ── Font setup: set_theme first, then override font (set_theme resets rcParams) ─
sns.set_theme(style="whitegrid", context="paper", font_scale=1.1)
plt.rcParams['font.family']        = 'serif'
plt.rcParams['font.serif']         = ['Nimbus Roman', 'FreeSerif', 'DejaVu Serif']
plt.rcParams['axes.unicode_minus'] = False

MIN_CALL_COUNT = 10   # filter out models with too few rows

_FIGSIZE_LABELED = (7.5, 12)  # panel 1: wide, with y-axis model names
_FIGSIZE_NARROW  = (3.5, 12)  # panels 2-5: narrow, no y-axis labels


def _build_model_stats(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Feature engineering + aggregation. Returns (model_stats, filtered_df)."""
    df = df.copy()

    df['gen_time_s']     = df['generation_time_ms'] / 1000.0
    df['ttft_s']         = df['time_to_first_token_ms'] / 1000.0
    df['net_gen_time_s'] = (df['gen_time_s'] - df['ttft_s']).clip(lower=0.001)
    df['tps']            = df['tokens_completion'] / df['net_gen_time_s']
    df.loc[df['tps'] > 500, 'tps'] = np.nan

    df['reasoning_ratio'] = (
        df['tokens_reasoning'] /
        df['tokens_completion'].replace(0, 1)
    )

    model_stats = df.groupby('model_display', sort=False).agg(
        median_tps           = ('tps',               'median'),
        median_ttft          = ('ttft_s',             'median'),
        median_completion    = ('tokens_completion',  'median'),
        mean_reasoning_ratio = ('reasoning_ratio',    'mean'),
        avg_cost             = ('cost_total',         'mean'),
        count                = ('generation_id',      'count'),
    ).reset_index()

    model_stats = model_stats[model_stats['count'] >= MIN_CALL_COUNT]
    filtered_df = df[df['model_display'].isin(model_stats['model_display'])].copy()
    return model_stats, filtered_df


def _cosmetics(ax):
    ax.tick_params(axis='y', labelsize=28)
    ax.tick_params(axis='x', labelsize=20)
    plt.setp(ax.get_yticklabels(), fontweight='bold')
    sns.despine(ax=ax, left=True)
    ax.xaxis.grid(True, linestyle='--', alpha=0.6)
    ax.yaxis.grid(False)


def _hide_ylabels(ax):
    """Remove y-axis labels and tick marks (for shared-axis narrow panels)."""
    ax.set_yticklabels([])
    ax.tick_params(axis='y', length=0)


def _annotate_non_reasoning(ax, non_reasoning: set):
    """Append '(NR)' in grey italic to y-axis labels for non-reasoning models."""
    new_labels = []
    for lbl in ax.get_yticklabels():
        text = lbl.get_text()
        new_labels.append(text + '  (NR)' if text in non_reasoning else text)
    ax.set_yticks(ax.get_yticks())   # fix locator before setting labels
    ax.set_yticklabels(new_labels, fontsize=28)
    # Re-apply bold to non-NR labels, grey italic for NR labels
    for lbl in ax.get_yticklabels():
        if lbl.get_text().endswith('(NR)'):
            lbl.set_color('#888888')
            lbl.set_style('italic')
        else:
            lbl.set_fontweight('bold')


def _save(fig, name: str):
    out = OUTPUT_DIR / name
    fig.savefig(out, dpi=600, bbox_inches='tight')
    plt.close(fig)
    print(f"[plot_inference] saved {out}")


def plot_dashboard(df: pd.DataFrame | None = None):
    if df is None:
        df = load_all_csv()

    # Drop models that have no eval data (inference-only entries)
    if INFERENCE_EXCLUDE:
        df = df[~df['internal_key'].isin(INFERENCE_EXCLUDE)]

    model_stats, filtered_df = _build_model_stats(df)

    palette_dict = {
        row['model_display']: row['model_color']
        for _, row in df[['model_display', 'model_color']].drop_duplicates().iterrows()
    }

    # ── Global order: sorted by Global HQI descending (same as Table 1) ─────
    # Highest HQI at top → list is HQI-ascending so barplot puts best at top
    stats_path = OUTPUT_DIR / 'model_stats_summary.csv'
    if stats_path.exists():
        stats_csv = pd.read_csv(stats_path)
        stats_csv['display'] = stats_csv['model'].apply(lambda k: get_model_style(k)[3])
        valid = set(model_stats['model_display'])
        global_order = [d for d in stats_csv['display'] if d in valid]
        # Append any models present in inference data but missing from eval CSV
        csv_set = set(global_order)
        for m in model_stats['model_display']:
            if m not in csv_set:
                global_order.append(m)
        # Reverse: barplot renders bottom-to-top, so lowest-HQI first = highest at top
        global_order = list(reversed(global_order))
    else:
        global_order = list(model_stats['model_display'])

    # ── Identify non-reasoning models (mean reasoning_ratio == 0) ────────────
    ms_idx = model_stats.set_index('model_display')
    non_reasoning = {
        m for m in model_stats['model_display']
        if ms_idx.loc[m, 'mean_reasoning_ratio'] == 0
    }

    # ── Panel 1: Cost (wide, y-axis labels shown with NR annotations) ────────
    fig, ax = plt.subplots(figsize=_FIGSIZE_LABELED)
    sns.barplot(data=model_stats, x='avg_cost', y='model_display',
                hue='model_display', order=global_order,
                ax=ax, palette=palette_dict, legend=False)
    ax.set_xscale('log')
    ax.set_xlim(left=1e-5)
    ax.set_xlabel('Average Cost per Task\nin USD — Log Scale\n(Lower is Better)', fontsize=22)
    ax.set_ylabel('')
    _cosmetics(ax)
    _annotate_non_reasoning(ax, non_reasoning)
    plt.tight_layout()
    _save(fig, 'fig_inference_cost.pdf')

    # ── Panel 2: Reasoning ratio (narrow, no y-axis labels) ──────────────────
    fig, ax = plt.subplots(figsize=_FIGSIZE_NARROW)
    sns.barplot(data=model_stats, x='mean_reasoning_ratio', y='model_display',
                hue='model_display', order=global_order,
                ax=ax, palette=palette_dict, legend=False)
    ax.set_xlabel('Reasoning Tokens /\nCompletion Tokens\n(0 to 1)', fontsize=22)
    ax.set_xlim(0, 1)
    ax.set_ylabel('')
    _cosmetics(ax)
    _hide_ylabels(ax)
    plt.tight_layout()
    _save(fig, 'fig_inference_reasoning.pdf')

    # ── Panel 3: Throughput (narrow, no y-axis labels) ────────────────────────
    fig, ax = plt.subplots(figsize=_FIGSIZE_NARROW)
    sns.barplot(data=model_stats, x='median_tps', y='model_display',
                hue='model_display', order=global_order,
                ax=ax, palette=palette_dict, legend=False)
    ax.set_xlabel('Median Output\nTokens per Second\n(Faster is Better)', fontsize=22)
    ax.set_ylabel('')
    _cosmetics(ax)
    _hide_ylabels(ax)
    plt.tight_layout()
    _save(fig, 'fig_inference_throughput.pdf')

    # ── Panel 4: TTFT (narrow, no y-axis labels) ──────────────────────────────
    fig, ax = plt.subplots(figsize=_FIGSIZE_NARROW)
    sns.barplot(data=model_stats, x='median_ttft', y='model_display',
                hue='model_display', order=global_order,
                ax=ax, palette=palette_dict, legend=False)
    ax.set_xscale('log')
    ax.set_xlabel('Median Time to\nFirst Token (s)\n— Log Scale\n(Lower is Better)', fontsize=22)
    ax.set_ylabel('')
    _cosmetics(ax)
    _hide_ylabels(ax)
    plt.tight_layout()
    _save(fig, 'fig_inference_ttft.pdf')

    # ── Panel 5: Verbosity (narrow, no y-axis labels) ─────────────────────────
    fig, ax = plt.subplots(figsize=_FIGSIZE_NARROW)
    sns.boxplot(data=filtered_df, x='tokens_completion', y='model_display',
                hue='model_display', order=global_order,
                ax=ax, palette=palette_dict, showfliers=False, legend=False)
    ax.set_xlabel('Total Completion\nTokens per Task\n(Output Length)', fontsize=22)
    ax.set_ylabel('')
    _cosmetics(ax)
    _hide_ylabels(ax)
    plt.tight_layout()
    _save(fig, 'fig_inference_verbosity.pdf')


def main():
    plot_dashboard()


if __name__ == '__main__':
    main()
