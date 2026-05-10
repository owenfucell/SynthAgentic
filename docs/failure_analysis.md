# Synthesis Failure Mode Analysis

**Source data**: `scripts/output/synth_failure_subtypes.csv`
**Population**: all rows with `syntax_ok=True AND synth_ok=False` across 32 models × 5 iterations (N=624)

> Updated 2026-03-09: re-evaluated gpt54 / gpt54pro with first-party pipeline (`reeval_from_csv.py`). N increased from 491 → 624 as both models had large rerun_ok counts from the collaborator's old evaluator.

---

## Checksum

```
624 total rows
├── 429  evaluator artifacts  (rerun_ok=True)   ← pipeline bug, not model error
└── 195  genuine failures     (rerun_ok=False)

Genuine failure subtype tags: 197 tag counts across 195 rows
  (2 rows carry dual tags: latch_inference + non_synthesizable)
  Tags are NON-EXCLUSIVE — a row can match multiple patterns.
```

**Verification**: 429 + 195 = 624. No `rerun_ok` row also carries a genuine subtype tag (mutually exclusive confirmed by audit).

---

## 1. Evaluator Artifact: Top-Module Misselection (N=292)

The original evaluation pipeline identified the top module using the first `module` keyword in the Verilog source, without stripping comments. For RTLLM multi-module tasks where a submodule appears before the task-named top module in the file, this selected the wrong top — Yosys then succeeded on the submodule, returned wrong metrics, and the pipeline incorrectly recorded `synth_ok=False`.

**This is an evaluator design error, not a model failure.**

Detection: re-running Yosys with the corrected `get_top()` (comment-stripping + task_id-derived candidate matching) succeeds for these rows.

Fix: `scripts/fix_rerun_ok.py` patches all 429 affected rows — 287/298 jobs re-synthesize successfully (298 had RTLLM testbenches; 131 VE-only rows skipped for simulation); 181 gain `simulation_pass=True`.

Artifact distribution by model (top affected):

| Model | rerun_ok rows |
|-------|-------------:|
| Gemini-2.5-Pro | 118 |
| GPT-5.4 | 69 |
| GPT-5.4-Pro | 68 |
| GPT-OSS-120B | 21 |
| Gemini-3-Flash | 17 |
| Gemini-3-Pro | 13 |
| LLaMA-4-Maverick | 13 |
| DeepSeek-V3.2 | 11 |
| Doubao-Seed16 | 10 |
| Gemini-2.5-Flash | 9 |
| GLM-5 | 9 |
| GPT-5.1 | 8 |
| Claude-3.5-Sonnet | 7 |
| Claude-4.5-Sonnet | 7 |
| GPT-4o | 7 |

Gemini-2.5-Pro was most severely affected among the original 30 models (+118 rows). After the first-party re-evaluation, GPT-5.4 (+69) and GPT-5.4-Pro (+68) emerged as the next most affected — their collaborator-provided CSVs used the old pipeline verbatim. This explains their dramatic ranking improvement after the fix (GPT-5.4-Pro: rank 14 → rank 2; GPT-5.4: rank 20 → rank 8).

**Implication for benchmarking**: Synthesis-aware evaluation of multi-module RTL is sensitive to evaluator top-module selection. The raw `synth_ok=False` rate on RTLLM tasks was conservatively overestimated by the evaluator, not by model incapability.

---

## 2. Stage-Wise Failure Taxonomy (all 624 rows)

The full failure pipeline has four distinct stages. A design that clears all four is then HQI-scored.

```
Stage 1  syntax failure           syntax_ok = False
Stage 2  synthesis non-realizability  synth_ok = False  ← Tier-2 subtypes below
Stage 3  behavioral mismatch      synth_ok = True, simulation_pass = False
Stage 4  QoR bloat                simulation_pass = True, HQI < 100
         (warning-carrying success: HQI = 100 but warning_count > golden_warning)
```

**This analysis covers Stage 2 only** — the 624 rows with `syntax_ok=True AND synth_ok=False`.

---

## 3. Tool-Adjudicated Synthesis Subtypes (N=195 genuine failures)

After removing the 429 evaluator artifacts, 195 genuine synthesis failures remain. Subtype tags are applied by deterministic pattern matching on Yosys stdout/stderr — they are tool-adjudicated, not manually assigned.

Tags are **non-exclusive**: 193 rows carry exactly 1 tag; 2 rows carry 2 tags (both are `latch_inference + non_synthesizable` on VerilogEval tasks). Total tag counts = 197.

| Subtype | Tag count | % of 197 | Root cause |
|---------|----------:|--------:|------------|
| `late_syntax_error` | 59 | 30.3% | Syntax accepted by iverilog but rejected at Yosys elaboration (malformed always block, misplaced begin/end, etc.) |
| `undefined_module` | 50 | 25.6% | Module referenced but not resolved — almost exclusively model omitting `top_module` wrapper on VerilogEval |
| `non_synthesizable` | 41 | 21.0% | Behavioral constructs valid in simulation but unsupported by synthesis: while loops with non-constant bounds, non-synthesizable initial blocks, etc. |
| `sim_construct` | 14 | 7.2% | Simulation-only system tasks (`$finish`, `$display`, `$monitor`, etc.) embedded in synthesized module body |
| `timeout` | 14 | 7.2% | Yosys did not complete within 30 s — pathologically large or deeply nested generated netlists (all VerilogEval; all closed-source models) |
| `invalid_nesting` | 11 | 5.6% | Illegal structural constructs: nested `always` blocks, `generate` inside `always`, mixed structural/behavioral |
| `latch_inference` | 3 | 1.5% | Missing `else` branch in `always_comb` causing unintended latch; Yosys strict mode rejects (3 tags, 2 rows — both dual-tagged with `non_synthesizable`) |
| `undefined_macro` | 2 | 1.0% | Unsupported `` `clog2 `` or similar compiler directives without a library header |
| `other` | 3 | 1.5% | Uncategorized Yosys errors (e.g., non-constant parameter expressions) |
| `comb_loop` | **0** | 0% | No combinational loops detected |
| `multiple_driver` | **0** | 0% | No multiple-driver conflicts detected |

**Absent subtypes**: `comb_loop=0` and `multiple_driver=0` are a meaningful finding — LLMs reliably avoid these two classic RTL structural pitfalls even when they fail at other dimensions. These should not be foregrounded as benchmark findings.

---

## 4. Breakdown by Dataset (genuine failures, N=195)

| Subtype | RTLLM (102 rows) | VerilogEval (93 rows) |
|---------|----------------:|---------------------:|
| `late_syntax_error` | 55 | 4 |
| `undefined_module` | 0 | 50 |
| `non_synthesizable` | 31 | 10 |
| `sim_construct` | 11 | 3 |
| `timeout` | 0 | 14 |
| `invalid_nesting` | 2 | 9 |
| `latch_inference` | 0 | 3 |
| `undefined_macro` | 2 | 0 |
| `other` | 1 | 2 |
| **Tag total** | **102** | **95** |

Note: tag totals (102+95=197) exceed row counts (102+93=195) because 2 VerilogEval rows carry dual tags.

**RTLLM** failures are dominated by `late_syntax_error` (54%) and `non_synthesizable` (30%) — models produce structurally acceptable but RTL-incomplete code, consistent with RTLLM's more complex multi-module task format.

**VerilogEval** failures cluster on `undefined_module` (54%) — model omits the required `top_module` wrapper — and `timeout` (13%), `invalid_nesting` (10%) — consistent with VerilogEval's single-module, interface-constrained format that invites interface wrapping errors.

---

## 5. Failure Patterns by Model Access Type

Model access type inferred from `MODEL_STYLE_MAP` marker shape: `o` = closed-source, `s` = open-source.

| Subtype | Closed-Source (103 tags) | Open-Source (92 tags) |
|---------|------------------------:|-----------------------:|
| `late_syntax_error` | **47 (46%)** | 12 (13%) |
| `undefined_module` | 13 (13%) | **37 (40%)** |
| `non_synthesizable` | 14 (14%) | **27 (29%)** |
| `sim_construct` | 2 (2%) | **12 (13%)** |
| `timeout` | **12 (12%)** | 0 (0%) |
| `invalid_nesting` | 9 (9%) | 2 (2%) |
| `latch_inference` | 3 (3%) | 0 (0%) |
| `undefined_macro` | 1 (1%) | 1 (1%) |
| `other` | 2 (2%) | 1 (1%) |

**Closed-source models** produce code that passes the parser but fails at Yosys elaboration (`late_syntax_error` 44%, `timeout` 12%) — consistent with generating syntactically plausible but structurally subtle RTL errors, including pathologically complex netlists.

**Open-source models** exhibit RTL discipline failures: `undefined_module` (40%, driven heavily by Mistral-Nemo), `non_synthesizable` (29%), `sim_construct` (13%). The pattern suggests training on simulation testbenches rather than synthesis-grade RTL.

Training data hypothesis: closed-source models have greater exposure to synthesis-grade Verilog and are less prone to simulation-style fallback, but may over-generate structural complexity; open-source models may have learned from simulation contexts.

---

## 6. Per-Model Failure Profile (genuine failures only)

Sorted by total genuine failure tag count:

| Model | late_syn | undef_mod | non_synth | sim_con | timeout | inv_nest | latch | macro | other | **Total** |
|-------|--------:|----------:|----------:|--------:|--------:|---------:|------:|------:|------:|----------:|
| Mistral-Nemo | 4 | **24** | **21** | 5 | 0 | 2 | 0 | 0 | 1 | **57** |
| GPT-4.1 | 5 | 3 | 0 | 0 | 1 | 1 | 0 | 0 | 1 | 11 |
| Gemini-2.5-Flash | **7** | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 1 | 9 |
| DeepSeek-V3.2 | 3 | 3 | 0 | 3 | 0 | 0 | 0 | 0 | 0 | 9 |
| GPT-4o | 0 | 4 | 3 | 0 | 0 | 2 | 1 | 0 | 0 | 9 |
| GPT-OSS-120B | 2 | 6 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 9 |
| GPT-5-Pro | 5 | 0 | 2 | 0 | 1 | 0 | 0 | 0 | 0 | 8 |
| Doubao-Seed16 | 0 | 1 | 4 | 1 | 0 | 0 | 0 | 1 | 0 | 7 |
| GPT-5.1 | 4 | 1 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 7 |
| Claude-3.5-Sonnet | 0 | 2 | 3 | 1 | 0 | 0 | 0 | 0 | 0 | 6 |
| LLaMA-4-Maverick | 0 | 3 | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 6 |
| GPT-5 | 5 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 6 |
| Claude-4.5-Sonnet | 0 | 0 | 0 | 1 | **4** | 0 | 0 | 0 | 0 | 5 |
| Grok-4.1-Fast | 1 | 0 | 3 | 0 | 0 | 0 | 1 | 0 | 0 | 4 |
| GPT-5-Nano | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 |
| GPT-5.2 | 3 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 4 |
| Gemini-2.5-Pro | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 |
| Gemini-3-Pro | 3 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 |
| GPT-5-Mini | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 |
| Claude-3.7-Sonnet | 0 | 0 | 0 | 0 | 0 | **3** | 0 | 0 | 0 | 3 |
| GPT-5.4 | 2 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 3 |
| GPT-5.4-Pro | 2 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 3 |
| Gemini-3-Flash | 0 | 0 | 0 | 0 | 0 | 2 | 1 | 0 | 0 | 3 |
| Claude-4.6-Opus | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 2 |
| GLM-5 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |
| Gemini-2.0-Flash | 0 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 2 |
| GPT-5.3-Codex | 0 | 0 | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 2 |
| MiniMax-M2.5 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 2 |

Note: models with 0 or 1 genuine failure are omitted. Dual-tag rows are counted once per tag.

Notable model-specific signatures:
- **Mistral-Nemo**: almost entirely `undefined_module` + `non_synthesizable` — systematic RTL discipline failure; 57 of the 195 genuine failures belong to this model alone
- **Claude-4.5-Sonnet**: 4/5 failures are `timeout` — generates excessively complex netlists that exhaust the Yosys budget
- **Claude-3.7-Sonnet**: all 3 failures are `invalid_nesting` — specific structural bug in always-block generation
- **Gemini-2.5-Flash**: dominated by `late_syntax_error` — code looks correct but has elaboration-time issues
- **DeepSeek-V3.2**: balanced split across `late_syntax_error`, `undefined_module`, `sim_construct`
- **GPT-5.4 / GPT-5.4-Pro**: each has only 3 genuine failures (2 `late_syntax_error` + 1 `timeout`), confirming their high capability; the large earlier apparent failure count was almost entirely evaluator artifacts (69 and 68 rerun_ok rows respectively)

---

## 7. Two-Tier Summary

```
Tier 1 — Stage-wise failure stages (full pipeline)
├── syntax failure              syntax_ok = False
├── synthesis non-realizability synth_ok = False
│   ├── Genuine failure subtypes (Tier 2, N=195, tool-adjudicated)
│   └── Evaluator artifact       rerun_ok, N=429 (top-module misselection bug)
├── behavioral mismatch         simulation_pass = False
└── QoR bloat                   HQI < 100 (area/delay above golden)

Tier 2 — Synthesis subtype taxonomy (genuine failures only)
├── late_syntax_error          — syntax accepted by parser, rejected at Yosys elaboration
├── undefined_module           — missing module definition / wrong top module name
├── non_synthesizable          — behavioral construct not supported in synthesis
├── sim_construct              — simulation-only system task in synthesized module
├── timeout                    — Yosys timeout (>30 s), pathological netlist
├── invalid_nesting            — illegal structural construct
├── latch_inference            — unintended latch from incomplete always_comb
├── undefined_macro            — unsupported compiler directive
├── other                      — uncategorized
├── [absent] comb_loop         — zero cases confirmed
└── [absent] multiple_driver   — zero cases confirmed
```
