"""
Pass Rate vs Global HQI scatter plot.

Demonstrates that pass rate can overestimate (or occasionally underestimate)
model capability compared to synthesis-quality-aware HQI.

Run:
    conda run -n graph python plot_passrate_vs_hqi.py
"""

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.lines as mlines
import pandas as pd

try:
    from adjustText import adjust_text
    HAS_ADJUST_TEXT = True
except ImportError:
    HAS_ADJUST_TEXT = False

from config import OUTPUT_DIR, get_model_style

# ── Font setup ────────────────────────────────────────────────────────────────
plt.rcParams['font.family']      = 'serif'
plt.rcParams['font.serif']       = ['Nimbus Roman', 'FreeSerif', 'DejaVu Serif']
plt.rcParams['axes.unicode_minus'] = False


def plot_passrate_vs_hqi():
    df = pd.read_csv(OUTPUT_DIR / 'model_stats_summary.csv')

    fig, ax = plt.subplots(figsize=(5.5, 3.2))

    # Diagonal y=x line
    ax.plot([0, 100], [0, 100], ls='--', color='gray', lw=1.2, zorder=1,
            label='Pass Rate = HQI')

    # Shade overestimation region (below diagonal)
    ax.fill_between([0, 100], [0, 100], [0, 0], alpha=0.06, color='#e74c3c',
                    zorder=0)
    ax.text(85, 18, 'Pass rate\noverestimates', fontsize=16, color='#c0392b',
            ha='center', style='italic', alpha=0.7)

    # Models to label (key outliers that illustrate ranking inversions / large gaps)
    label_models = {
        'gpt41', 'gpt54', 'gpt54pro', 'gemini20flash001',
        'claude37sonnet', 'gemini25flash', 'llama4maverick',
        'gemini3propreview', 'mistralnemo', 'gpt5mini',
    }

    texts = []
    for _, row in df.iterrows():
        color, size, marker, display = get_model_style(row['model'])
        # Scale down marker sizes for this compact figure
        s = min(size * 0.35, 120)
        ax.scatter(row['pass_best_of_5'], row['global_hqi'],
                   color=color, s=s, marker='o',
                   edgecolor='black', linewidth=0.6, zorder=5)

        if row['model'] in label_models:
            t = ax.annotate(
                display, (row['pass_best_of_5'], row['global_hqi']),
                fontsize=7, fontweight='bold', color=color,
                bbox=dict(facecolor='white', alpha=0.75, edgecolor='none',
                          boxstyle='round,pad=0.15'),
                zorder=6,
            )
            texts.append(t)

    if HAS_ADJUST_TEXT:
        adjust_text(texts, ax=ax,
                    arrowprops=dict(arrowstyle='->', color='gray', lw=0.7,
                                   alpha=0.5))

    # Draw a connecting arrow for the GPT-4.1 vs GPT-5.4 ranking inversion
    gpt41 = df[df['model'] == 'gpt41'].iloc[0]
    gpt54 = df[df['model'] == 'gpt54'].iloc[0]
    mid_x = (gpt41['pass_best_of_5'] + gpt54['pass_best_of_5']) / 2
    mid_y = (gpt41['global_hqi'] + gpt54['global_hqi']) / 2
    ax.annotate('Ranking\ninversion',
                xy=(mid_x, mid_y), fontsize=8, color='#c0392b',
                ha='center', va='top',
                fontweight='bold',
                xytext=(mid_x - 12, mid_y + 2),
                arrowprops=dict(arrowstyle='->', color='#c0392b', lw=0.8),
                zorder=7)

    ax.set_xlabel('Best-of-5 Pass Rate (%)', fontsize=10, fontweight='bold')
    ax.set_ylabel('Global HQI (0\u2013100)', fontsize=10, fontweight='bold')
    ax.set_xlim(15, 95)
    ax.set_ylim(10, 92)
    ax.tick_params(labelsize=8)
    ax.grid(True, alpha=0.25, linewidth=0.5)

    # Legend
    legend_elements = [
        mlines.Line2D([0], [0], ls='--', color='gray', lw=1.2,
                      label='Pass Rate = HQI'),
    ]
    ax.legend(handles=legend_elements, loc='upper left', fontsize=7.5,
              framealpha=0.85)

    plt.tight_layout()
    out = OUTPUT_DIR / 'fig_passrate_vs_hqi.pdf'
    plt.savefig(out, dpi=600, bbox_inches='tight')
    plt.close()
    print(f"[plot_passrate_vs_hqi] saved {out}")


if __name__ == '__main__':
    plot_passrate_vs_hqi()
