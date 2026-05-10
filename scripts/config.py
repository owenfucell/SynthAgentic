"""
Shared configuration: paths, model styles, category mappings, slug mappings.
All other scripts import from here.
"""

import os
from pathlib import Path

# ── Paths ─────────────────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"
DATA_DIR    = SCRIPTS_DIR / "data"
EVAL_DIR    = BASE_DIR / "eval_results"
BASELINE_CSV  = DATA_DIR / "golden_reference.csv"
MANIFEST_CSV  = SCRIPTS_DIR / "task_manifest.csv"
ALL_CSV       = DATA_DIR / "inference_log.csv"
TECH_DIR    = BASE_DIR / "Tech"
YOSYS       = os.environ.get("YOSYS", "yosys")
IVERILOG    = "iverilog"

OUTPUT_DIR  = SCRIPTS_DIR / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# ── Nangate45 baseline ─────────────────────────────────────────────────────────
# After running scripts/resynth_golden_nangate45.py, golden_reference.csv gains
# ng45_area_est / ng45_delay_est columns.  tech_ablation_results.csv already has
# nangate45_area_est / nangate45_delay_est for all synth_ok=True model designs.
# load_data.load_combined() uses these to replace generic area/delay with nangate45.
NANGATE45_LIB       = TECH_DIR / "nangate" / "NangateOpenCellLibrary_typical.lib"
GOLDEN_BASELINE_DIR = BASE_DIR / "full_baseline_stats"
TECH_ABLATION_CSV   = OUTPUT_DIR / "tech_ablation_results.csv"

# ── Model style map ───────────────────────────────────────────────────────────
# key -> (color, scatter_size, marker, display_name)
MODEL_STYLE_MAP = {
    'golden baseline (expert human)': ('black',   550, '*', 'Golden Baseline (Human Expert)'),
    # Claude (Anthropic)
    'claudeopus46':   ('#4a0082', 290, 'o', 'Claude-4.6-Opus'),
    'claudesonnet46': ('#ba55d3', 290, 'o', 'Claude-4.6-Sonnet'),
    'claudesonnet45': ('#9932cc', 270, 'o', 'Claude-4.5-Sonnet'),
    'claude37sonnet': ('#da70d6', 260, 'o', 'Claude-3.7-Sonnet'),
    'claude35sonnet': ('#dda0dd', 230, 'o', 'Claude-3.5-Sonnet'),
    # Gemini (Google)
    'gemini3propreview':   ('#8b0000', 290, 'o', 'Gemini-3-Pro'),
    'gemini3flashpreview': ('#ff6347', 290, 'o', 'Gemini-3-Flash'),
    'gemini25pro':         ('#b22222', 230, 'o', 'Gemini-2.5-Pro'),
    'gemini25flash':       ('#ff7f50', 230, 'o', 'Gemini-2.5-Flash'),
    'gemini20flash001':    ('#ffa07a', 170, 'o', 'Gemini-2.0-Flash'),
    # GPT (OpenAI)
    'gpt54pro':      ('#00003a', 290, 'o', 'GPT-5.4-Pro'),
    'gpt54':         ('#000055', 290, 'o', 'GPT-5.4'),
    'gpt53codex':    ('#191970', 290, 'o', 'GPT-5.3-Codex'),
    'gpt5pro':       ('#000066', 290, 'o', 'GPT-5-Pro'),
    'gpt52':         ('#000080', 290, 'o', 'GPT-5.2'),
    'gpt51':         ('#0000cd', 290, 'o', 'GPT-5.1'),
    'gpt5':          ('#4169e1', 290, 'o', 'GPT-5'),
    'gpt5mini':      ('#add8e6', 290, 'o', 'GPT-5-Mini'),
    'gpt5nano':      ('#e0ffff', 290, 'o', 'GPT-5-Nano'),
    'gpt4o20241120': ('#1e90ff', 230, 'o', 'GPT-4o'),
    'gpt41':         ('#87cefa', 230, 'o', 'GPT-4.1'),
    'gptoss120b':    ('#00ced1', 290, 's', 'GPT-OSS-120B'),
    # Qwen (Alibaba)
    'qwen35plus0215': ('#ff8c00', 290, 'o', 'Qwen3.5-Plus'),
    'qwen35397ba17b': ('#ffb84d', 290, 's', 'Qwen3.5-397B-OSS'),
    # DeepSeek
    'deepseekv32': ('#008080', 290, 's', 'DeepSeek-V3.2'),
    # GLM (Zhipu)
    'glm5': ('#228b22', 290, 's', 'GLM-5'),
    # Kimi (MoonshotAI)
    'kimik25': ('#00fa9a', 290, 's', 'Kimi-K2.5'),
    # MiniMax
    'minimaxm25': ('#ff00ff', 290, 's', 'MiniMax-M2.5'),
    # Seed (ByteDance / Doubao)
    'seed16': ('#32cd32', 290, 's', 'Doubao-Seed16'),
    # LLaMA (Meta)
    'llama4maverick': ('#8a2be2', 290, 's', 'LLaMA-4-Maverick'),
    # Grok (xAI)
    'grok41fast': ('#2f4f4f', 290, 'o', 'Grok-4.1-Fast'),
    # Mistral
    'mistralnemo': ('#ffc107', 290, 's', 'Mistral-Nemo'),
    # GPT-4o-Mini (inference log only, no eval results)
    'gpt4omini':   ('#87ceeb', 200, 'o', 'GPT-4o-Mini'),
}

def get_model_style(model_key: str):
    """Return (color, size, marker, display_name) for a model internal key."""
    k = str(model_key).lower().strip()
    return MODEL_STYLE_MAP.get(k, ('gray', 300, 'o', model_key.capitalize()))

# ── Models excluded from inference figures (inference-only, no eval data) ─────
INFERENCE_EXCLUDE = {'gpt4omini'}

# ── Slug -> internal key mapping (for all.csv model_permaslug column) ────────
SLUG_TO_KEY = {
    'openai/gpt-5.4-pro':                              'gpt54pro',
    'openai/gpt-5.4-pro-20260305':                     'gpt54pro',
    'openai/gpt-5.4':                                  'gpt54',
    'openai/gpt-5.4-20260305':                         'gpt54',
    'openai/gpt-5-pro-2025-10-06':                     'gpt5pro',
    'openai/gpt-5.3-codex-20260224':                   'gpt53codex',
    'openai/gpt-5.2-20251211':                          'gpt52',
    'openai/gpt-5.1-20251113':                          'gpt51',
    'openai/gpt-5-2025-08-07':                          'gpt5',
    'openai/gpt-5-mini-2025-08-07':                     'gpt5mini',
    'openai/gpt-5-nano-2025-08-07':                     'gpt5nano',
    'openai/gpt-4o-2024-11-20':                         'gpt4o20241120',
    'openai/gpt-4.1-2025-04-14':                        'gpt41',
    'openai/gpt-oss-120b':                              'gptoss120b',
    'anthropic/claude-4.6-opus-20260205':               'claudeopus46',
    'anthropic/claude-4.6-sonnet-20260217':             'claudesonnet46',
    'anthropic/claude-4.5-sonnet-20250929':             'claudesonnet45',
    'anthropic/claude-3-7-sonnet-20250219':             'claude37sonnet',
    'anthropic/claude-3.5-sonnet':                      'claude35sonnet',
    'google/gemini-3-pro-preview-20251117':             'gemini3propreview',
    'google/gemini-3-flash-preview-20251217':           'gemini3flashpreview',
    'google/gemini-2.5-pro':                            'gemini25pro',
    'google/gemini-2.5-flash':                          'gemini25flash',
    'google/gemini-2.0-flash-001':                      'gemini20flash001',
    'deepseek/deepseek-v3.2-20251201':                  'deepseekv32',
    'z-ai/glm-5-20260211':                              'glm5',
    'moonshotai/kimi-k2.5-0127':                        'kimik25',
    'minimax/minimax-m2.5-20260211':                    'minimaxm25',
    'bytedance-seed/seed-1.6-20250625':                 'seed16',
    'qwen/qwen3.5-plus-20260216':                       'qwen35plus0215',
    'qwen/qwen3.5-397b-a17b-20260216':                  'qwen35397ba17b',
    'meta-llama/llama-4-maverick-17b-128e-instruct':    'llama4maverick',
    'x-ai/grok-4.1-fast':                              'grok41fast',
    'mistralai/mistral-nemo':                           'mistralnemo',
    'openai/gpt-4o-mini':                               'gpt4omini',
}


# ── Category mapping (baseline row index -> category label) ──────────────────
CATEGORY_MAPPING = {
    'Combinational Logic':    [1, 5, 12, 13, 15, 19, 20, 21, 22, 30, 33, 37, 41, 42, 45,
                               51, 54, 57, 59, 62, 63, 65, 66, 70, 71, 77, 78, 81, 82, 85,
                               89, 93, 99, 100, 103, 104, 106, 108, 110, 121, 123, 127, 130,
                               131, 132, 139, 141, 143, 150, 154, 158],
    'Basic Sequential':       [4, 24, 27, 36, 48, 49, 60, 64, 74, 84, 91, 96, 107, 109,
                               113, 119, 120, 124, 135, 147, 187, 188, 189, 197],
    'Counters & Sequences':   [2, 10, 17, 23, 39, 43, 55, 61, 73, 80, 83, 90, 92, 98, 102,
                               116, 134, 136, 145, 146, 151, 156, 157, 161, 162, 163, 164,
                               183, 184, 185, 186, 191, 192, 193, 194, 195, 196, 200],
    'FSM & Protocols':        [3, 6, 7, 8, 14, 25, 28, 31, 32, 38, 52, 53, 68, 69, 72, 76,
                               79, 86, 87, 88, 94, 95, 101, 105, 112, 115, 117, 118, 125,
                               128, 133, 137, 138, 140, 148, 149, 153, 155, 165, 166, 190],
    'Arithmetic & Datapath':  [29, 34, 44, 50, 97, 122, 126, 129, 152, 167, 168, 169, 170,
                               171, 172, 173, 174, 175, 176, 177, 178, 179, 180, 181, 182,
                               199, 201],
    'Memory & Buffers':       [144, 159, 160, 198, 202],
    'Waveform Reverse Eng.':  [11, 18, 35, 40, 46, 47, 58, 67, 75, 111, 114, 142],
    'Bug Fixing':             [9, 16, 26, 56],
}
