# Experiment Progress

## Project Overview

**Goal**: Benchmark LLMs on hardware design (Verilog) tasks using VerilogEval + RTLLM datasets.
**Venue**: GLSVLSI 2026
**Base dir**: `GLSVLSI/SynthScope/` (relative to repo root)

---

## Dataset

- **202 tasks total**: 155 VerilogEval + 47 RTLLM
- **5 iterations** per model per task (best-of-5 evaluation)
- **30 models** evaluated (as of latest run: 30,300 rows)
- **8 hardware categories** defined in `config.py::CATEGORY_MAPPING`

### Task manifest (`task_manifest.csv`)
Canonical source of truth for task identity, generated once from `claude35sonnet_iter1_eval.csv`
(the reference file against which CATEGORY_MAPPING row numbers were originally written).

Columns: `eval_row`, `task_id`, `source`, `category`

Output location: `scripts/task_manifest.csv` (inside scripts/, not project root)

Regenerate with: `conda run -n graph python scripts/build_manifest.py`

---

## Metrics

### HQI (Hardware Quality Index) — per attempt, 0–100

```
Gate 1: syntax_ok AND synth_ok AND simulation_pass  →  else return 0.0
Gate 2: golden_area > 0 AND golden_delay > 0        →  else return NaN (no reference)

cost = 0.5 * (area_est / golden_area)
     + 0.5 * (delay_est / golden_delay)
     + 0.1 * max(0, warning_count - golden_warning)   # relative, not absolute

HQI = min(100 / cost, 100)
```

- **Return 0.0**: model failed (syntax/synth/sim gate)
- **Return NaN**: model passed but no golden reference (task excluded from Global HQI denominator)
- **Return float**: scored attempt

### Coverage (complexity-weighted pass rate)

```
coverage = sum(golden_complexity for passed tasks) / sum(golden_complexity for all tasks) * 100
```

Only tasks with valid `golden_complexity` are included. Tasks missing from `baseline.csv` are excluded from denominator (not imputed).

### Global HQI

```
global_hqi = sum(best_hqi * golden_complexity for tasks with reference)
           / sum(golden_complexity for tasks with reference)
```

Only tasks with non-NaN `best_hqi` (i.e., passed AND has golden reference) contribute.

**Terminology**: The metric family is unified under HQI:
- **HQI** — single-attempt score (0–100)
- **Global HQI** — complexity-weighted aggregate of task-level best-of-5 HQI (column `global_hqi` in `model_stats_summary.csv`)
- **Expected HQI** — complexity-weighted per-attempt mean HQI (the `exp_pivot` heatmap)

> We refer to the complexity-weighted aggregate of task-level HQI as Global HQI.
> ("GPA" was a legacy alias; now removed from all code and figures.)

### Warning penalty rationale

The warning term uses `max(0, warning_count - golden_warning)` (excess warnings above golden baseline) rather than the absolute `warning_count`. This avoids penalizing models for tasks where the golden reference itself produces warnings (common in complex RTLLM designs). A model that matches the golden quality should never be penalized for warnings the golden design also has.

### Complexity weighting rationale

`raw_complexity` is a 1–24 proxy for design difficulty, derived from Verilog source analysis (dep_edges_ast). Weighting by complexity means that passing harder tasks contributes more to both Coverage and Global HQI. This prevents a model from "gaming" the benchmark by reliably solving trivial tasks while failing complex ones.

---

## Key Design Decisions

### 1. No imputation of missing golden references
8 tasks in `eval_results/` are not in `baseline.csv`. Previously these were imputed with `golden_area = max * 1.5`, `golden_complexity = 36` (far above real max of 24), artificially inflating the denominator and depressing coverage to ~70%.

**Fix**: Missing golden values stay NaN. `calc_attempt_hqi` returns NaN (not 0) for these tasks. They are excluded from both coverage denominator and Global HQI denominator.

**Effect**: Coverage jumps from ~70% → ~93% for top models (this is the real number).

### 2. Category assignment via task_id (not row number)
CATEGORY_MAPPING uses row numbers from `claude35sonnet_iter1_eval.csv`. Other models may have different task orderings. All scripts now join category from `task_manifest.csv` by `task_id`.

### 3. Warning penalty is relative to golden
Previously: `W_WARN * warning_count` (absolute, penalizes even trivially-warned correct designs)
Now: `W_WARN * max(0, warning_count - golden_warning)` (only excess warnings above golden baseline)

### 4. Top-module detection for RTLLM multi-module files
The original eval pipeline used `re.search(r"module\s+(\w+)", code)` — i.e., the first module name in the file. For RTLLM tasks with submodules defined before the top-level module, this picked the wrong top. The corrected `get_top()` logic:
1. Strip `//` and `/* */` comments to avoid false matches in comment text.
2. If task is RTLLM (`task_id.startswith("RTL_")`), derive candidate name `task_id[4:]` (e.g. `RTL_barrel_shifter` → `barrel_shifter`) and match it first.
3. Fall back to first module keyword in comment-stripped source.

This fix resolved 292/481 apparent synthesis failures that were pipeline artifacts (see `failure_analysis.md`).

### 5. Two-heatmap strategy: Best-of-5 vs Per-attempt
Best-of-5 HQI (`verif_pivot`) measures **capability upper bound** — whether the model can produce a correct, efficient design given 5 attempts. Per-attempt HQI (`exp_pivot`) measures **deployment expected value** — quality of a single call in production. Both perspectives are meaningful and shown as separate heatmaps.

### 6. Global HQI denominator consistency
`n_ref` (number of tasks with valid golden reference) is a task-level property that must be identical for all models. Enforced by `assert stats_df['n_ref'].nunique() == 1` in `build_model_stats()`. After `synthesize_missing_golden.py` and the Nangate45 baseline switch, n_ref = 176 for all models.

---

## Output Figures (scripts/output/)

| File | Description |
|------|-------------|
| `fig_coverage_vs_gpa.pdf` | Main scatter: Coverage (x) vs Global HQI (y), with inset zoom for dense cluster, ±1 std CI bars, per-company legend. Generated by `plot_scaling.py`. |
| `fig_category_heatmap_best5.pdf` | Category × Model heatmap — Best-of-5 HQI (capability upper bound) |
| `fig_category_heatmap_perattempt.pdf` | Category × Model heatmap — Per-attempt expected HQI (deployment estimate) |
| `fig_coverage_vs_gpa_simple.pdf` | Simplified scatter (no inset, from `plot_eval.py`) |
| `fig_inference_throughput.pdf` | Generation throughput (output tokens/sec) per model |
| `fig_inference_ttft.pdf` | Time-to-First-Token latency per model |
| `fig_inference_verbosity.pdf` | Output length distribution (completion tokens) per model |
| `fig_inference_reasoning.pdf` | Reasoning token ratio ("thinking" vs "typing") per model |
| `fig_inference_cost.pdf` | Average API cost per task per model |

### CSV outputs
| File | Description |
|------|-------------|
| `model_stats_summary.csv` | Per-model coverage, global_hqi, pass_best_of_5, n_tasks, n_ref |
| `category_best5_hqi_pivot.csv` | Category × Model pivot of best-of-5 HQI |
| `category_expected_hqi_pivot.csv` | Category × Model pivot of per-attempt HQI |
| `per_iter_std.csv` | Per-model ±1 std across 5 iterations (cov_std, gpa_std) |
| `synth_failure_subtypes.csv` | Per-row synthesis failure subtype tags from Yosys re-run |
| `tech_ablation_results.csv` | Per-design area/delay across 4 tech libraries |

Regenerate all figures:

```bash
conda run -n graph python scripts/run_all.py
```

This runs all 6 steps: metrics → CSV summaries → heatmaps → simple scatter → inference dashboard → main scatter (`fig_coverage_vs_gpa.pdf`). Use `--skip-inference` or `--skip-eval` to skip individual steps.

---

## Scripts Architecture

```
scripts/
├── config.py                    # Paths, MODEL_STYLE_MAP, CATEGORY_MAPPING, SLUG_TO_KEY
├── build_manifest.py            # Generate task_manifest.csv (run once when task list changes)
├── load_data.py                 # Data loading: load_manifest, load_baseline, load_eval_results, load_combined
├── compute_metrics.py           # HQI, coverage, Global HQI, category pivot
├── plot_scaling.py              # fig_coverage_vs_gpa.pdf (main capability scatter, inset zoom)
├── plot_eval.py                 # heatmaps + fig_coverage_vs_gpa_simple.pdf
├── plot_inference.py            # 5 inference dashboard PDFs (throughput/TTFT/verbosity/reasoning/cost)
├── run_all.py                   # Master pipeline: metrics + heatmaps + inference + main scatter (all 6 steps)
├── detect_synth_subtypes.py     # Re-run Yosys on syntax_ok+synth_fail rows; classify failure subtypes
├── fix_rerun_ok.py              # Patch eval CSVs for rows wrongly marked synth_ok=False (wrong top-module)
├── synthesize_missing_golden.py # Synthesize golden refs for 8 tasks absent from baseline.csv
├── tech_ablation.py             # Re-synthesize passing designs with 4 tech libraries; Spearman ρ
├── failure_analysis.md          # Detailed synthesis failure taxonomy and per-model breakdown
├── task_manifest.csv            # Generated by build_manifest.py; source of truth for task/category mapping
└── output/                      # Generated PDFs and CSVs
```

---

## Models Evaluated (32 total)

**Anthropic**: Claude-3.7-Sonnet, Claude-4.6-Sonnet, Claude-4.6-Opus
**OpenAI**: GPT-4o, GPT-4.1, GPT-5, GPT-5-Mini, GPT-5-Nano, GPT-5.3-Codex, GPT-5-Pro, GPT-5.4, GPT-5.4-Pro
**Google**: Gemini-2.0-Flash, Gemini-2.5-Flash, Gemini-2.5-Pro, Gemini-3-Pro
**DeepSeek**: DeepSeek-V3.2
**Alibaba**: Qwen3.5-Plus, Qwen3.5-397B-OSS
**ByteDance**: Doubao-Seed16
**Meta**: LLaMA-4-Maverick
**xAI**: Grok-4.1-Fast
**MiniMax**: MiniMax-M2.5
**MoonshotAI**: Kimi-K2.5
**Mistral**: Mistral-Nemo
**Zhipu**: GLM-5
**GPT-OSS**: GPT-OSS-120B

(Marker shapes: ○ closed source, □ open-source)

---

## Experimental Results (from `scripts/output/model_stats_summary.csv`)

**Task accounting**: 202 total tasks; 202 have valid complexity annotations (Coverage denominator); 176 additionally have valid golden quality references (Global HQI denominator).

**Current model count**: 32 models. gpt54/gpt54pro first-party re-evaluated 2026-03-09.

### Full ranking (sorted by Global HQI, best-of-5) — 32 models

| Rank | Model | Coverage (%) | Global HQI | Pass B5 (%) |
|------|-------|-------------|-----------|-------------|
| 1 | Gemini-3-Pro | 87.51 | 85.07 | 89.60 |
| 2 | **GPT-5.4-Pro** | **84.50** | **81.34** | **81.19** |
| 3 | Gemini-3-Flash | 83.75 | 81.24 | 86.63 |
| 4 | GPT-5.3-Codex | 83.75 | 80.84 | 87.62 |
| 5 | GPT-5-Pro | 82.56 | 80.51 | 86.63 |
| 6 | Claude-4.6-Sonnet | 82.88 | 78.17 | 86.14 |
| 7 | Claude-4.6-Opus | 81.38 | 78.03 | 84.65 |
| 8 | **GPT-5.4** | **75.78** | **74.66** | **73.76** |
| 9 | GPT-5.1 | 76.96 | 73.47 | 79.21 |
| 10 | Claude-3.5-Sonnet | 75.13 | 73.06 | 81.68 |
| 11 | Claude-3.7-Sonnet | 75.03 | 72.27 | 82.18 |
| 12 | GPT-5.2 | 72.66 | 72.20 | 77.72 |
| 13 | Claude-4.5-Sonnet | 73.84 | 71.55 | 78.71 |
| 14 | GPT-4o | 71.15 | 68.00 | 78.22 |
| 15 | Gemini-2.5-Pro | 63.72 | 64.30 | 69.80 |
| 16 | MiniMax-M2.5 | 60.28 | 62.98 | 69.80 |
| 17 | GPT-4.1 | 66.74 | 62.81 | 76.73 |
| 18 | GLM-5 | 62.54 | 62.61 | 70.79 |
| 19 | Kimi-K2.5 | 62.11 | 62.24 | 67.82 |
| 20 | Qwen3.5-Plus | 59.96 | 60.27 | 69.31 |
| 21 | DeepSeek-V3.2 | 59.42 | 58.79 | 66.34 |
| 22 | GPT-OSS-120B | 56.30 | 58.76 | 65.84 |
| 23 | Qwen3.5-397B-OSS | 55.22 | 58.24 | 67.82 |
| 24 | Doubao-Seed16 | 51.13 | 53.28 | 63.86 |
| 25 | GPT-5 | 48.22 | 50.48 | 52.97 |
| 26 | LLaMA-4-Maverick | 49.95 | 48.80 | 61.39 |
| 27 | Grok-4.1-Fast | 47.26 | 47.47 | 56.44 |
| 28 | Gemini-2.5-Flash | 46.61 | 47.30 | 60.40 |
| 29 | GPT-5-Mini | 49.30 | 46.61 | 45.54 |
| 30 | Gemini-2.0-Flash | 40.90 | 39.56 | 54.46 |
| 31 | GPT-5-Nano | 36.81 | 35.01 | 42.08 |
| 32 | Mistral-Nemo | 22.28 | 18.06 | 33.66 |

> GPT-5.4-Pro and GPT-5.4 numbers updated 2026-03-09 after first-party re-evaluation with corrected pipeline. Previous preliminary values (HQI 63.46 / 59.54) were severely underestimated due to evaluator top-module misselection artifacts (69 and 68 rerun_ok rows respectively).

### Key observations

- **Tier 1 (Global HQI ≥ 71)**: Gemini-3-Pro/Flash, GPT-5.4-Pro, GPT-5.3-Codex, GPT-5-Pro, Claude-4.6 family, GPT-5.4, GPT-5.1/5.2, Claude-3.5/3.7/4.5-Sonnet (13 models). Clear separation from the rest.
- **Tier 2 (Global HQI 58–71)**: GPT-4o, Gemini-2.5-Pro, MiniMax, GPT-4.1, GLM-5, Kimi, Qwen3.5, DeepSeek, GPT-OSS. Dense cluster.
- **Tier 3 (Global HQI < 55)**: Doubao-Seed16, GPT-5 base, LLaMA-4, Grok-4.1-Fast, Gemini-2.5-Flash, GPT-5-Mini, Gemini-2.0-Flash, GPT-5-Nano, Mistral-Nemo.
- **Gemini-3-Pro leads** on both axes (coverage 87.51%, Global HQI 85.07).
- **GPT-5.4-Pro (rank 2, HQI 81.34)** is the strongest OpenAI non-Pro/Codex model, narrowly trailing Gemini-3-Flash. **GPT-5.4 (rank 8, HQI 74.66)** is solidly in Tier 1. The ~6.7 HQI Pro advantage is consistent with previous model families.
- **GPT-5 family ordering (non-monotonic)**: GPT-5-Pro (80.51) ≈ GPT-5.3-Codex (80.84) >> GPT-5.4-Pro (81.34) > GPT-5.1 (73.47) ≈ GPT-5.4 (74.66) > GPT-5.2 (72.20) >> GPT-5 base (50.48) >> GPT-5-Mini (46.61) >> GPT-5-Nano (35.01).
- **Open-source best**: DeepSeek-V3.2 (rank 21) and Qwen3.5-397B-OSS (rank 23). Closed-source frontier holds ~15–20 HQI advantage.
- **Mistral-Nemo** remains the clear outlier (Global HQI=18.06).

---

## Synthesis Failure Analysis

Full details in `scripts/failure_analysis.md`. Key findings:

### Checksum (N=624)
```
624 total  =  429 evaluator artifacts  +  195 genuine failures
Genuine subtypes: 197 tag counts across 195 rows (tags non-exclusive; 2 dual-tag rows)
```

> Updated 2026-03-09: re-evaluated gpt54/gpt54pro with first-party pipeline. N increased from 491 → 624.

### Evaluator artifact — top-module misselection (N=429, 68.8%)
These are **not model failures**. The original eval selected the first `module` keyword in the file without stripping comments, picking a submodule instead of the task-named top on RTLLM multi-module designs. After correcting `get_top()` in `fix_rerun_ok.py`:
- 287/298 re-synthesized successfully; 181 gained `simulation_pass=True`
- Most impacted: Gemini-2.5-Pro (+118 rows), GPT-5.4 (+69), GPT-5.4-Pro (+68)
- GPT-5.4-Pro: rank 14 → rank 2; GPT-5.4: rank 20 → rank 8 (after fix)
- **Key insight**: synthesis-aware benchmarking of multi-module RTL is sensitive to evaluator top-module selection; raw `synth_ok=False` rates on RTLLM were overestimated by the evaluator, not by model incapability

### Tool-adjudicated synthesis subtypes (N=195 genuine failures, 197 tags)
Tags are non-exclusive (193 rows carry 1 tag; 2 rows carry 2 tags: `latch_inference + non_synthesizable`).

| Subtype | Tags | % of 197 | Notes |
|---------|-----:|--------:|-------|
| `late_syntax_error` | 59 | 30.3% | Passes iverilog, rejected at Yosys elaboration |
| `undefined_module` | 50 | 25.6% | Missing `top_module` wrapper (VerilogEval) or submodule |
| `non_synthesizable` | 41 | 21.0% | while loops, initial blocks, behavioral constructs |
| `sim_construct` | 14 | 7.2% | `$finish`/`$display` in synthesized module body |
| `timeout` | 14 | 7.2% | Yosys >30 s (all VerilogEval; all closed-source) |
| `invalid_nesting` | 11 | 5.6% | Nested always blocks, generate inside always |
| `latch_inference` | 3 | 1.5% | Missing else branch in always_comb (rare) |
| `undefined_macro` | 2 | 1.0% | Unsupported compiler directives |
| `other` | 3 | 1.5% | Uncategorized Yosys errors |
| `comb_loop` | **0** | 0% | Zero confirmed |
| `multiple_driver` | **0** | 0% | Zero confirmed |

`comb_loop=0` and `multiple_driver=0`: LLMs reliably avoid these two classic RTL structural pitfalls — do not foreground as headline findings.

---

## Nangate45 as Primary Scoring Baseline (2026-03-07)

**Motivation**: Tech ablation showed that the three real tech libs are essentially interchangeable (rho > 0.99), while generic synthesis correlates with real libs at only rho ~0.84-0.85. Using nangate45 directly as the HQI scoring baseline is more defensible for a hardware design benchmark.

**Changes made**:
- scripts/resynth_golden_nangate45.py (new): re-synthesizes all 787 golden designs with NangateOpenCellLibrary_typical.lib, writes ng45_area_est/ng45_delay_est to golden_reference.csv
- scripts/config.py: added NANGATE45_LIB, GOLDEN_BASELINE_DIR, TECH_ABLATION_CSV
- scripts/load_data.py: load_combined() uses ng45 golden area/delay; joins tech_ablation_results.csv to replace model area_est/delay_est with nangate45 values for all synth_ok=True rows
- scripts/compute_metrics.py: Gate 3 in calc_attempt_hqi: NaN area_est (nangate45 timeout) returns 0.0
- scripts/synthesize_missing_golden.py: run_synthesis_nangate45() added, writes ng45_area_est/ng45_delay_est for newly synthesized golden tasks

**Results after switch** (2026-03-07):
- n_ref: 180 to 176 (4 tasks whose nangate45 golden synthesis failed, excluded from Global HQI)
- Golden synthesis: 752/787 success, 35 failed (area=0), 0 timeout
- Model designs: 25,166 synth_ok=True rows replaced with nangate45 area/delay (full coverage)

**Coverage gap fix** (patch_ablation_missing.py):
- tech_ablation.py was run before fix_rerun_ok.py, missing 287 rows that were originally
  synth_ok=False (wrong top-module) but later corrected. Of these, 181 had simulation_pass=True
  and would have been scored inconsistently (generic area vs nangate45 golden).
- scripts/patch_ablation_missing.py (new): finds synth_ok=True rows not in tech_ablation_results.csv,
  re-synthesizes with nangate45, appends to tech_ablation_results.csv.
  Result: 283/287 success, 4 failed. tech_ablation_results.csv now has 25,166 rows = full coverage.

**Pipeline prerequisite** (run once after checkout or after fix_rerun_ok.py):
    conda run -n graph python scripts/resynth_golden_nangate45.py --workers 64
    conda run -n graph python scripts/patch_ablation_missing.py --workers 32

---

## Tech Library Ablation Study

**Script**: `scripts/tech_ablation.py`
**Output**: `scripts/output/tech_ablation_results.csv`

**Purpose**: Validate that the HQI metric computed with Yosys generic synthesis (area in gate-equivalent units) produces rankings that are robust across real technology nodes. If Spearman ρ between generic and real-lib metrics is high, the generic ranking is a reliable proxy.

**4 tech libraries evaluated**:
| Key | Library | Process Node |
|-----|---------|-------------|
| `generic` | Yosys built-in gate library | Technology-independent |
| `nangate45` | NangateOpenCellLibrary | 45 nm |
| `ihp_sg13g2` | IHP SG13G2 stdcell | 130 nm (BiCMOS) |
| `osu035` | OSU 0.35-µm standard cell | 350 nm |

**Methodology**: All `synth_ok=True` rows from eval_results are re-synthesized with each library. For each metric (area_est, delay_est, gate_count), Spearman ρ is computed across all library pairs per model.

**Synthesis flow** (all 4 libs use the same flow up to ABC):
```
read_verilog -sv <file>
hierarchy -check -top <top>
proc; opt; flatten; opt;
synth -noalumacc -top <top>
[dfflibmap + abc -liberty <lib>]  ← real libs only
stat [-liberty <lib>]
```

For generic, the ABC gate map uses `-g gates -dff`.

**CLI examples**:
```bash
# Full ablation (all models, all iters)
conda run -n graph python scripts/tech_ablation.py --workers 64

# Single model, iter1 only
conda run -n graph python scripts/tech_ablation.py --models gpt4o20241120 --iters iter1
```

### Spearman ρ results (from `tech_ablation_results.csv`, n=22,260 designs with area > 0)

**Global pairwise ρ — area:**

| | generic | nangate45 | ihp_sg13g2 | osu035 |
|---|---:|---:|---:|---:|
| **generic** | 1.0000 | 0.8462 | 0.8476 | 0.8564 |
| **nangate45** | 0.8462 | 1.0000 | 0.9961 | 0.9937 |
| **ihp_sg13g2** | 0.8476 | 0.9961 | 1.0000 | 0.9946 |
| **osu035** | 0.8564 | 0.9937 | 0.9946 | 1.0000 |

**Global pairwise ρ — delay:**

| | generic | nangate45 | ihp_sg13g2 | osu035 |
|---|---:|---:|---:|---:|
| **generic** | 1.0000 | 0.8170 | 0.8114 | 0.8243 |
| **nangate45** | 0.8170 | 1.0000 | 0.9947 | 0.9934 |
| **ihp_sg13g2** | 0.8114 | 0.9947 | 1.0000 | 0.9898 |
| **osu035** | 0.8243 | 0.9934 | 0.9898 | 1.0000 |

**Per-model-iter mean ρ (generic vs 3 real libs, area, n≥10 designs):**
- Overall mean: **0.8482** — range 0.74–0.92 across all model-iters
- Best: gpt5_iter5 (0.9154), gpt41_iter1 (0.9017)
- Lowest: grok-4.1-fast iter1 (0.7593), gpt5nano iter4 (0.7369)

**Synthesis success rates:**
| Library | Success | % |
|---------|--------:|---:|
| generic | 22,922/24,879 | 92.1% |
| nangate45 | 22,351/24,879 | 89.8% |
| ihp_sg13g2 | 22,350/24,879 | 89.8% |
| osu035 | 22,428/24,879 | 90.1% |

**Key findings:**
1. The three real tech libraries agree with each other at ρ > 0.99 — they are essentially interchangeable for ranking purposes.
2. Generic synthesis correlates with real libs at ρ ≈ 0.84–0.86 (area) and ρ ≈ 0.81–0.82 (delay). This is moderate-to-strong, not perfect. The gap arises because generic gate mapping omits technology-specific cell selection and drive-strength optimization.
3. Since HQI uses the ratio `area_est / golden_area` (both synthesized with the same flow), the absolute unit cancels. What matters is that the generic flow preserves rank order — confirmed at ρ ≈ 0.85.
4. ~2% of designs synthesize successfully with generic but fail with real libs (cell library limitations), and ~8% fail all flows — these are excluded from the ablation comparison.

---

## Known Issues / TODOs

### ✅ Completed

- [x] The 8 tasks missing from `baseline.csv` synthesized for golden references. n_ref 173→180→176 (4 failed nangate45).
- [x] `adjustText` warning in `fig_coverage_vs_gpa.pdf` — benign, no further action possible.
- [x] ±1 std CI bands added to scatter plot (`per_iter_std.csv`).
- [x] SLUG_TO_KEY covers all 32 eval models + date-suffix variants.
- [x] Axis labels explicitly state N=202 (coverage) / N=176 (Global HQI).
- [x] `run_all.py` calls `plot_scaling.py` as step 6.
- [x] Tech ablation Spearman ρ documented (area ρ≈0.85, delay ρ≈0.82 generic vs real; ρ>0.99 between real libs).
- [x] HQI scoring switched from generic to nangate45 (full coverage: 27,056 synth_ok=True rows).
- [x] tech_ablation.py / detect_synth_subtypes.py: added `--append` + `--models` for incremental new-model processing.
- [x] GPT-5.4 and GPT-5.4-Pro eval CSVs integrated, pipeline fixes applied, figures regenerated (32 models).
- [x] Inference log updated with gpt54/gpt54pro activity data (40,128 rows).
- [x] gpt4omini excluded from `fig_inference_*.pdf` via `INFERENCE_EXCLUDE` in config.py.
- [x] Inference data completeness verified: all 32 eval models present in inference_log.csv (gpt4omini has 2 rows — inference-only, correctly excluded from figures).
- [x] Inset zoom region verified: X 44–74, Y 44–70 still covers Tier 2 cluster correctly; gpt54 (60.93, 59.54) and gpt54pro (64.37, 63.46) both within bounds.
- [x] failure_analysis.md updated to 32-model numbers: N=491, 298 evaluator artifacts, 193 genuine failures, 195 tag counts.
- [x] **First-party re-eval of gpt54/gpt54pro** — `scripts/reeval_from_csv.py` written and executed (2026-03-09). Re-evaluated all 2020 rows from `extracted_design` using corrected pipeline (iverilog + Yosys generic + simulation). Full pipeline re-run: detect_synth_subtypes → fix_rerun_ok → tech_ablation → patch_ablation_missing → run_all. Results are now first-party and no longer preliminary.
- [x] failure_analysis.md updated to post-reeval numbers: N=624, 429 evaluator artifacts, 195 genuine failures, 197 tag counts.
- [x] **Inset zoom region needs update** — after reeval, gpt54pro moved to (84.50, 81.34) and gpt54 to (75.78, 74.66), both now in Tier 1; neither is in the inset region (X 44–74, Y 44–70). Inset still correctly covers the Tier 2 cluster.
- [x] **Figure 4 redesign** — shared y-axis with global HQI order; panel 1 wide with NR annotations; panels 2–5 narrow with hidden y-axis; NR watermark removed. All fonts enlarged for readability. N=180→176 fixed in Figure 1 y-axis label.

### 🔲 Remaining TODOs (before paper submission)

1. **Paper writing** — all figures and CSVs are ready for the current 32-model dataset. Confirm final model list with co-authors before writing §Results.

## Changelog

### 2026-03-08 — GPT-5.4 and GPT-5.4-Pro added (external data)

**Data source**: eval CSVs provided by collaborator (ran with old pipeline — old top-module bug still present). Fixed via standard pipeline below.

**Files added to `eval_results/`**: 20 files — `gpt54_iter{1-5}_eval.csv` + `_summary.json`, `gpt54pro_iter{1-5}_eval.csv` + `_summary.json`

**`scripts/config.py`** — added to both `MODEL_STYLE_MAP` and `SLUG_TO_KEY`:
- `gpt54pro` → `openai/gpt-5.4-pro`, display "GPT-5.4-Pro", color `#00003a`
- `gpt54`    → `openai/gpt-5.4`,     display "GPT-5.4",     color `#000055`

**`scripts/detect_synth_subtypes.py`** — added `--models` filter and `--append` mode (idempotent: removes model's old rows before appending). Run for new models:
```bash
conda run -n graph python scripts/detect_synth_subtypes.py \
  --models gpt54 gpt54pro --append --workers 32
```
Result: 10 failure rows found (6 `rerun_ok`, 4 genuine). Total subtypes CSV: 491 rows.

**`scripts/fix_rerun_ok.py`** — re-run (idempotent for already-fixed models; picks up 6 new rerun_ok rows from gpt54/gpt54pro):
```bash
conda run -n graph python scripts/fix_rerun_ok.py --workers 32
```
Result: 298 rerun_ok rows processed total; 293 successful, 187 gained simulation_pass=True.

**`scripts/tech_ablation.py`** — added `--append` mode (idempotent: removes model's old rows from tech_ablation_results.csv before appending). Run for new models:
```bash
conda run -n graph python scripts/tech_ablation.py \
  --models gpt54 gpt54pro --append --workers 32
```

**`scripts/patch_ablation_missing.py`** — run after ablation to fill any remaining synth_ok=True rows missing from tech_ablation_results.csv:
```bash
conda run -n graph python scripts/patch_ablation_missing.py --workers 32
```

**Note**: These CSVs were generated with the old evaluation pipeline (pre-fix). The pipeline above corrects the top-module bug. A full re-run with the correct techlib is planned — at that point the entire pipeline should be re-run from scratch.

**Inference log update** (`scripts/data/inference_log.csv`):
- Source: `openrouter_activity_2026-03-08.csv` (date range 2026-03-05 → 2026-03-07)
- Filtered to gpt-5.4 / gpt-5.4-pro only (excluded Gemini rows from other researcher)
- Dropped 13 NaN finish_reason rows (tokens_completion=0, failed generations)
- Appended 2,032 rows: gpt54=1,015 + gpt54pro=1,017
- inference_log.csv: 38,096 → 40,128 rows
- SLUG_TO_KEY: added `-20260305` date-suffix variants (same internal keys)
- Regenerated all 5 `fig_inference_*.pdf` with 32 models (gpt4omini excluded via `INFERENCE_EXCLUDE` in config.py — inference-only, no eval data)

### 2026-03-09 — Figure 4 redesign (shared y-axis, global HQI order) + paper edits

**plot_inference.py** — complete `plot_dashboard` rewrite:
- All 5 panels now use `global_order`: models sorted by Global HQI descending (same order as Table 1 in paper), loaded from `output/model_stats_summary.csv` and mapped via `get_model_style()`
- **Panel 1 (cost)**: `_FIGSIZE_LABELED = (7.5, 12)` — wide panel showing y-axis model names; non-reasoning models (mean_reasoning_ratio == 0) annotated with grey italic `(NR)` suffix via `_annotate_non_reasoning()`
- **Panels 2–5 (reasoning, throughput, TTFT, verbosity)**: `_FIGSIZE_NARROW = (3.5, 12)` — narrow panels with y-axis hidden (`_hide_ylabels()`), same model order as panel 1
- Removed "Non-Reasoning LLM" watermark from reasoning panel; NR annotation now appears directly on y-axis labels in panel 1
- X-axis titles use 3-line descriptive format (fontsize=22); y-axis label size 28pt, x-axis tick size 20pt
- Added `_hide_ylabels()` and `_annotate_non_reasoning()` helper functions
- Fixed matplotlib FixedLocator warning: `ax.set_yticks(ax.get_yticks())` before `set_yticklabels()`

**plot_scaling.py** — Figure 1 fixes:
- Y-axis label corrected: N=180 → N=176 (matches actual n_ref after nangate45 switch)
- All fonts enlarged ×2 (source figure 19in wide → rendered at 7in = 0.368 scale; old 11pt → 4pt unreadable, new 22pt → ~8pt readable): model labels 11→22, axis labels 18/13→24/20, legend 14/16→20/22, inset ticks 10→18
- Figure height 8→9in

**LaTeX (results.tex)** — Figure 4 layout updated:
- Panel 1 minipage: `0.185\linewidth` → `0.33\linewidth`, `width=\linewidth` → `height=3.5in`
- Panels 2–5 minipages: `0.185\linewidth` → `0.155\linewidth`, `width=\linewidth` → `height=3.5in`
- Changed `[t]` alignment to `[b]` so subcaption text aligns at bottom of each panel
- All 5 panels share the same height (3.5in), ensuring the row aligns visually

**Other paper edits (tex/)**:
- `intro.tex`: compressed Para 4+5 — removed specific percentage figures; now 2 sentences summarizing three-tier structure and failure taxonomy divergence
- `background.tex`: §Background restructured from paper-catalog list to argumentative narrative; closing sentence: "The blind spot is consistent: all prior benchmarks stop at simulation correctness..."
- `method.tex`: added HQI coefficient justification after formula ("Equal weights for area and delay reflect standard QoR practice...")
- `results.tex`: added Table 1 (all 32 models × Coverage/Global HQI/Expected HQI, two-panel minipage, tier annotation, † open-weight); merged §4.5+§4.6+§4.7 into single `\subsection{Synthesis Failure Analysis}` with `\paragraph` subheadings

### 2026-03-07 — Inference figure polish

**plot_inference.py**:
- Fixed font: moved `plt.rcParams` serif setup to *after* `sns.set_theme()` (which was overriding the font back to sans-serif)
- Removed `ax.set_title(...)` from all 5 figures (titles not appropriate for paper figures)
- `fig_inference_reasoning.pdf`: added "Non-Reasoning LLM" watermark (gray, alpha=0.25, fontsize=38) over the bottom region where `mean_reasoning_ratio == 0`, positioned dynamically based on zero-ratio model indices (later replaced by NR annotations in 2026-03-09 redesign)



### 2026-03-06 — Reference leak fix & heatmap split

**compute_metrics.py** — critical logic fixes:
- Added `has_valid_ref` flag (task-level: golden_area > 0 AND golden_delay > 0)
- Added `attempt_hqi_refonly` = `attempt_hqi` masked to NaN for no-ref tasks
- `build_best_of_5` now aggregates `attempt_hqi_refonly` (not raw `attempt_hqi`), so `max()` can no longer convert NaN → 0 via failed attempts on no-reference tasks
- `build_model_stats` uses `has_valid_ref` mask instead of `dropna(best_hqi)` to select Global HQI denominator
- Added `assert stats_df['n_ref'].nunique() == 1` — verified: all 30 models have n_ref=173
- Renamed `pass_at_1` → `pass_best_of_5` (it was always best-of-5, not pass@1)
- `build_category_pivot` now accepts `value_col` and `model_order` parameters
- `build_all_metrics` returns 4-tuple: `(stats_df, verif_pivot, exp_pivot, per_attempt)`
  - `verif_pivot`: best-of-5 HQI (`best_hqi`) — capability upper bound
  - `exp_pivot`: per-attempt HQI (`attempt_hqi_refonly`) — expected quality per call

**plot_eval.py** — two heatmaps now use genuinely different data:
- `fig_category_heatmap_best5.pdf` ← `verif_pivot` (best-of-5 HQI)
- `fig_category_heatmap_perattempt.pdf` ← `exp_pivot` (per-attempt expected HQI)

**load_data.py** — docstring corrected (removed stale "imputes with 1.5x max" text)

**run_all.py** — updated to 4-tuple, two separate CSV outputs (`category_best5_hqi_pivot.csv`, `category_expected_hqi_pivot.csv`), two heatmaps use correct separate pivots

**plot_scaling.py** — axis labels updated to explicitly state denominators:
- X: `Verification Coverage on Complexity-Backed Tasks (Best-of-5, N=194)`
- Y: `Global HQI on Reference-Backed Tasks (Best-of-5, N=173)`

### 2026-03-06 — Pipeline calibration fix, missing golden references, CI bands

**Synthesis failure taxonomy** (`scripts/detect_synth_subtypes.py`, new):
- Re-runs Yosys on all 481 `syntax_ok=True AND synth_ok=False` rows to classify failure subtypes
- Key finding: `comb_loop=0`, `multiple_driver=0` in practice
- **292/481 rows tagged `rerun_ok`**: pipeline artifact — original eval picked wrong top-module for RTLLM multi-module designs (submodule used instead of task-named top), causing spurious `synth_ok=False`
- Output: `scripts/output/synth_failure_subtypes.csv`
- Detailed analysis: `scripts/failure_analysis.md`

**Pipeline calibration fix** (`scripts/fix_rerun_ok.py`, new):
- Re-synthesizes all 292 `rerun_ok` rows using corrected `get_top()` (comment-stripping + task_id-derived name as priority)
- Backs up 99 affected eval CSVs to `eval_results_backup/` before patching
- 287/292 successfully re-synthesized; 181 now have `simulation_pass=True`
- Model impact examples: Qwen3.5-Plus +15.45 coverage / +14.85 Global HQI; GPT-5-Nano +15.45 / +14.30; GPT-5-Pro +6.98 / +9.83

**Missing golden references** (`scripts/synthesize_missing_golden.py`, new):
- Synthesizes verified golden designs for 8 tasks absent from `golden_reference.csv`
- 7/8 RTLLM verified designs synthesized successfully; `VE_conwaylife` sourced from best eval result
- `RTL_clkgenerator`: synthesis fails (contains `$finish`), excluded from Global HQI but contributes to coverage
- Appended 8 rows to `scripts/data/golden_reference.csv` (779 → 787 rows)
- **n_ref: 173 → 180; Coverage N: 194 → 202**

**CI error bars** (`scripts/plot_scaling.py`, `scripts/run_all.py`):
- `plot_scaling()` now accepts optional `std_df` with columns `[model, cov_std, gpa_std]`
- `run_all.py` writes `per_iter_std.csv` (±1 std across 5 iterations per model)
- `fig_coverage_vs_gpa.pdf` now shows ±1 std error bars on each scatter point
- Axis labels updated: N=202 (coverage), N=180 (Global HQI)

**SLUG_TO_KEY fix** (`scripts/config.py`):
- Added `gpt4omini` to `MODEL_STYLE_MAP` and `SLUG_TO_KEY` (was dropping GPT-4o-Mini rows from inference log)

**adjustText suppression** (`scripts/plot_scaling.py`):
- Added `contextlib.redirect_stdout/stderr` at import time (best-effort)
- Warning still appears at runtime because adjustText uses `sys.__stdout__` (C-level, not redirectable from Python); benign — arrows render correctly via `ax.annotate` fallback

### 2026-03-07 — Nangate45 as primary scoring baseline; ablation coverage fix

**Nangate45 switch** (§Nangate45 as Primary Scoring Baseline):
- Replaced generic Yosys synthesis with NangateOpenCellLibrary_typical as the HQI scoring baseline.
  Both model designs and golden references now use nangate45 area/delay consistently.
-  (new): parallel re-synthesis of all 787 golden designs.
  Result: 752 success, 35 failed (excluded from Global HQI), 0 timeout.
-   updated: joins tech_ablation_results.csv for model
  nangate45 area/delay; uses ng45_area_est/ng45_delay_est from golden_reference.csv for golden.
-  Gate 3 added: NaN area_est (nangate45 timeout) → score 0.0.
- :  added for future tasks.

**Ablation coverage gap fix**:
- Discovered 287 synth_ok=True rows missing from tech_ablation_results.csv: designs fixed by
  fix_rerun_ok.py (top-module correction) after the main ablation was run. Of these, 181 had
  simulation_pass=True and would have been scored with generic area vs nangate45 golden.
-  (new): synthesizes missing rows with nangate45, appends to
  tech_ablation_results.csv. Result: 283/287 success, 4 failed. Total: 25,166 rows (100% coverage).
- Model stats updated: all 25,166 synth_ok=True rows now use consistent nangate45 area/delay.

**Net metric changes**:
- n_ref: 180 → 176 (4 tasks excluded: nangate45 golden synthesis failed)
- Global HQI scores shift upward (real cell lib optimizes more efficiently; ratio narrows)
- Coverage and ranking order largely preserved

### 2026-03-06 — Marker size reduction & inset region update

**config.py** — marker sizes reduced ~35% across all models:
- Most models: 450 → 290; older/smaller models: 350 → 230, 250 → 170
- Golden star: 800 → 550
- Legend font fixed: `prop={'family': 'serif'}` + `leg.get_title().set_fontfamily('serif')` added to `ax.legend()`

**plot_scaling.py** — inset zoom region updated twice:
- Original: X 37–65, Y 30–60 (included empty low-left space; gpt5nano now outside at coverage=36.8)
- After pipeline fix: X 44–67, Y 41–63 (covers dense middle cluster: coverage 47–64, Global HQI 44–60)
- After nangate45 baseline switch (2026-03-07): X 44–74, Y 44–70 (scores shifted upward; dense middle cluster now coverage 46–72, Global HQI 46–68)
