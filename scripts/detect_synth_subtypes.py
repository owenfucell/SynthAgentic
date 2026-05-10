#!/usr/bin/env python3
"""
detect_synth_subtypes.py

Re-runs Yosys on all rows where syntax_ok=True AND synth_ok=False, then
parses the synthesis log to assign fine-grained failure subtypes.

Subtype tags (non-exclusive, tool-adjudicated):
  comb_loop            Yosys detected a combinational loop
  multiple_driver      Multiple drivers on a net
  latch_inference      Latch inferred for a signal
  undefined_module     Module referenced but not found
  sim_construct        Simulation-only construct ($finish/$display etc.)
  unsupported_construct  Unsupported Verilog/SystemVerilog feature
  timeout              Yosys did not finish within YOSYS_TIMEOUT seconds
  other                None of the above matched

Output: scripts/output/synth_failure_subtypes.csv
  model, iter_num, task_id, source,
  comb_loop, multiple_driver, latch_inference, undefined_module,
  sim_construct, unsupported_construct, timeout, other,
  error_snippet

Usage:
    conda run -n graph python scripts/detect_synth_subtypes.py
    conda run -n graph python scripts/detect_synth_subtypes.py --workers 128
"""

import os
import re
import glob
import argparse
import subprocess
import tempfile
import pandas as pd
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
from tqdm import tqdm

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR   = Path(__file__).resolve().parent.parent
EVAL_DIR   = BASE_DIR / "eval_results"
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

YOSYS         = os.environ.get("YOSYS", "yosys")
YOSYS_TIMEOUT = 30  # seconds

# ── Error patterns (applied to combined stdout+stderr) ─────────────────────────
# Non-exclusive: a single log may match multiple patterns.
# Checked in order; all matching tags are set to True.
PATTERNS = {
    # Structural / module-level
    "comb_loop":             re.compile(r"combinat\w*\s+loop|loop.*combinat", re.IGNORECASE),
    "multiple_driver":       re.compile(r"multiple\s+driver", re.IGNORECASE),
    "undefined_module":      re.compile(r"module\s+[`'\"]?\w+[`'\"]?\s+not\s+found"
                                        r"|not part of the design"
                                        r"|referenced\w*.*not.*part", re.IGNORECASE),
    # Non-synthesizable constructs (parse ok, but no hardware mapping)
    "non_synthesizable":     re.compile(r"non.synthesizable"
                                        r"|while loops.*only.*constant"
                                        r"|multiple edge sensitive"
                                        r"|found non.synthesizable event"
                                        r"|yields non.constant value"
                                        r"|for.loop.*not constant"
                                        r"|procedural.*not constant", re.IGNORECASE),
    "invalid_nesting":       re.compile(r"invalid nesting of always"
                                        r"|invalid.*always.*block", re.IGNORECASE),
    # Latch inference (WARNING or ERROR level)
    "latch_inference":       re.compile(r"latch\s+inferred|inferred\s+latch", re.IGNORECASE),
    # Simulation constructs executed during synthesis
    "sim_construct":         re.compile(r"\$finish|\$stop|\$display|\$write"
                                        r"|\$monitor|\$dumpfile|\$dumpvars"
                                        r"|\$error|\$fatal", re.IGNORECASE),
    # Syntax accepted by iverilog but rejected by Yosys parser
    "late_syntax_error":     re.compile(r"syntax error", re.IGNORECASE),
    # Undefined macros / compiler directives
    "undefined_macro":       re.compile(r"undefined macro|unimplemented compiler directive"
                                        r"|undefined.*`\w+", re.IGNORECASE),
}

_FN_RE = re.compile(r"(.+)_iter(\d+)_eval\.csv")


# ── Synthesis helpers ──────────────────────────────────────────────────────────

def _strip_comments(code: str) -> str:
    """Remove // line comments and /* block comments */ so module names aren't
    accidentally matched inside comment text."""
    code = re.sub(r"//[^\n]*", "", code)
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.DOTALL)
    return code


def get_top(code: str, source: str, task_id: str = "") -> str:
    if source == "VerilogEval":
        return "top_module"
    clean = _strip_comments(code)
    # RTLLM: try task_id-derived name first ("RTL_barrel_shifter" → "barrel_shifter")
    if task_id.startswith("RTL_"):
        candidate = task_id[4:]
        if re.search(r"\bmodule\s+" + re.escape(candidate) + r"\b", clean):
            return candidate
    # Fallback: first module keyword in the file (comment-stripped)
    m = re.search(r"\bmodule\s+(\w+)", clean)
    return m.group(1) if m else "top"


def run_yosys(code: str, top: str) -> tuple[str, int]:
    """Write code to a temp file, run Yosys.
    Returns (combined stdout+stderr, returncode).
    returncode=-1 signals a timeout.
    """
    with tempfile.NamedTemporaryFile(suffix=".v", mode="w", delete=False) as f:
        f.write(code)
        v_file = f.name
    try:
        script = (
            f"read_verilog -sv {v_file}; "
            f"hierarchy -check -top {top}; "
            f"proc; opt; flatten; opt; "
            f"synth -noalumacc -top {top}; "
            f"abc -g gates -dff -script +strash;map;print_stats; "
            f"stat;"
        )
        r = subprocess.run(
            [YOSYS, "-p", script],
            capture_output=True, text=True, timeout=YOSYS_TIMEOUT,
        )
        return r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired:
        return "__TIMEOUT__", -1
    finally:
        os.unlink(v_file)


def classify(yosys_out: str, returncode: int) -> dict:
    """Apply pattern matching to produce subtype tag dict.

    Special cases:
      timeout           returncode == -1 (subprocess.TimeoutExpired)
      rerun_ok          returncode == 0  — our re-run succeeded, meaning we
                        cannot reproduce the original failure; original failure
                        cause is unclassifiable from log alone.
      extraction_failed set externally before calling (empty extracted_design)
    """
    tags: dict = {k: False for k in PATTERNS}
    tags["timeout"]           = (returncode == -1)
    tags["rerun_ok"]          = False
    tags["extraction_failed"] = False
    tags["other"]             = False

    if tags["timeout"]:
        tags["error_snippet"] = ""
        return tags

    # If our re-run succeeded (exit 0), the original failure cannot be
    # reproduced deterministically — mark and skip pattern search.
    if returncode == 0:
        tags["rerun_ok"] = True
        tags["error_snippet"] = ""
        return tags

    matched_any = False
    for tag, pat in PATTERNS.items():
        if pat.search(yosys_out):
            tags[tag] = True
            matched_any = True
    tags["other"] = not matched_any

    snippet = ""
    for line in yosys_out.splitlines():
        if "ERROR" in line:
            snippet = line.strip()[:200]
            break
    tags["error_snippet"] = snippet
    return tags


# ── Worker ─────────────────────────────────────────────────────────────────────

def process_row(args: tuple) -> dict:
    model, iter_num, task_id, source, code = args
    base = {"model": model, "iter_num": iter_num,
            "task_id": task_id, "source": source}

    if not isinstance(code, str) or not code.strip():
        return {
            **base,
            **{k: False for k in PATTERNS},
            "timeout": False, "rerun_ok": False,
            "extraction_failed": True, "other": False,
            "error_snippet": "",
        }

    top = get_top(code, source, task_id)
    out, rc = run_yosys(code, top)
    tags = classify(out, rc)
    return {**base, **tags}


# ── Main ───────────────────────────────────────────────────────────────────────

def collect_tasks(models: list[str] | None = None) -> list[tuple]:
    tasks = []
    for f in sorted(glob.glob(str(EVAL_DIR / "*_iter*_eval.csv"))):
        m = _FN_RE.match(Path(f).name)
        if not m:
            continue
        model_key, iter_num = m.group(1), int(m.group(2))
        if models and model_key not in models:
            continue
        df = pd.read_csv(
            f, usecols=["task_id", "source", "syntax_ok", "synth_ok", "extracted_design"]
        )
        fail = df[(df["syntax_ok"] == True) & (df["synth_ok"] == False)]
        for _, row in fail.iterrows():
            tasks.append((model_key, iter_num,
                          row["task_id"], row["source"], row["extracted_design"]))
    return tasks


def main():
    parser = argparse.ArgumentParser(description="Detect synthesis failure subtypes via Yosys re-run")
    parser.add_argument("--workers", type=int, default=64,
                        help="Parallel Yosys workers (default: 64)")
    parser.add_argument("--output", default=str(OUTPUT_DIR / "synth_failure_subtypes.csv"))
    parser.add_argument("--models", nargs="*",
                        help="Subset of model keys to process (default: all). "
                             "Use with --append to add new models without reprocessing all.")
    parser.add_argument("--append", action="store_true",
                        help="Append results to existing output CSV instead of overwriting. "
                             "Rows for models already present in the CSV are removed first "
                             "so this is idempotent.")
    args = parser.parse_args()

    tasks = collect_tasks(models=args.models)
    print(f"Rows to re-synthesize: {len(tasks)}  |  workers: {args.workers}")

    records = []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(process_row, t): t for t in tasks}
        for fut in tqdm(as_completed(futs), total=len(futs), desc="Re-synthesizing"):
            try:
                records.append(fut.result())
            except Exception as e:
                t = futs[fut]
                print(f"  ERROR {t[0]}/iter{t[1]}/{t[2]}: {e}")

    out_df = pd.DataFrame(records).sort_values(["model", "iter_num", "task_id"])

    if args.append and Path(args.output).exists():
        existing = pd.read_csv(args.output)
        # Remove any stale rows for the models we just processed (idempotent)
        if args.models:
            existing = existing[~existing["model"].isin(args.models)]
        combined = pd.concat([existing, out_df], ignore_index=True).sort_values(
            ["model", "iter_num", "task_id"]
        )
        combined.to_csv(args.output, index=False)
        print(f"\nAppended {len(out_df)} rows (total {len(combined)}) → {args.output}")
        out_df = combined
    else:
        out_df.to_csv(args.output, index=False)
        print(f"\nSaved {len(out_df)} rows → {args.output}")

    # ── Summary ────────────────────────────────────────────────────────────────
    tag_cols = list(PATTERNS.keys()) + ["timeout", "rerun_ok", "extraction_failed", "other"]
    print("\n=== Synthesis failure subtype distribution ===")
    for tag in tag_cols:
        if tag in out_df.columns:
            n = int(out_df[tag].sum())
            pct = 100.0 * n / max(len(out_df), 1)
            print(f"  {tag:25s}: {n:4d}  ({pct:.1f}%)")

    # Per-tag: which tasks are most affected (top 5)
    print("\n=== Most affected tasks per subtype ===")
    for tag in tag_cols:
        if tag not in out_df.columns or out_df[tag].sum() == 0:
            continue
        top5 = (out_df[out_df[tag]]
                .groupby("task_id").size()
                .sort_values(ascending=False)
                .head(5))
        print(f"  {tag}: {top5.to_dict()}")


if __name__ == "__main__":
    main()
