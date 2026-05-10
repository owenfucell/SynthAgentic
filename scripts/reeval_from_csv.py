#!/usr/bin/env python3
"""
reeval_from_csv.py

First-party re-evaluation of LLM-generated Verilog from existing eval CSVs.

Reads each eval CSV's `extracted_design` column and re-runs the full evaluation
pipeline with the corrected evaluator:
  1. Syntax check   (iverilog -g2012 -t null)
  2. Synthesis      (Yosys generic, corrected get_top())
  3. Simulation     (iverilog + vvp with RTLLM / VerilogEval testbenches)

Overwrites the following columns in-place:
  syntax_ok, synth_ok, simulation_pass, sim_output_snippet,
  area_est, delay_est, gate_count, logic_depth, dff_count,
  warning_count, latch_warn, width_warn, unconn_warn, eval_timeout

All other columns (including extracted_design, prompt, raw_complexity,
dep_edges_ast, etc.) are preserved from the original file.

Usage:
    conda run -n graph python scripts/reeval_from_csv.py \\
        --models gpt54 gpt54pro --workers 64

    # Dry run (no files written):
    conda run -n graph python scripts/reeval_from_csv.py \\
        --models gpt54 gpt54pro --dry-run

    # All models (re-evaluate everything):
    conda run -n graph python scripts/reeval_from_csv.py --workers 64

After this script completes, run the full analysis pipeline:
    conda run -n graph python scripts/detect_synth_subtypes.py --models gpt54 gpt54pro --append --workers 64
    conda run -n graph python scripts/tech_ablation.py --models gpt54 gpt54pro --append --workers 64
    conda run -n graph python scripts/patch_ablation_missing.py --workers 32
    conda run -n graph python scripts/run_all.py
"""

import argparse
import glob
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
from tqdm import tqdm

# ── Paths ───────────────────────────────────────────────────────────────────────
BASE_DIR    = Path(__file__).resolve().parent.parent
EVAL_DIR    = BASE_DIR / "eval_results"
BACKUP_DIR  = BASE_DIR / "eval_results_backup"
RTLLM_DIR   = BASE_DIR / "RTLLM"

# VE testbenches — use cache from ICLAD/structure if present
_ICLAD_VE_CACHE = Path(__file__).resolve().parent.parent.parent.parent / \
    "ICLAD" / "structure" / "ve_testbenches"
VE_TB_DIR = _ICLAD_VE_CACHE if _ICLAD_VE_CACHE.exists() else \
    Path(__file__).resolve().parent / "ve_testbenches"

YOSYS         = os.environ.get("YOSYS", "yosys")
IVERILOG      = "iverilog"
VVP           = "vvp"
SIM_TIMEOUT   = 30   # seconds
SYNTH_TIMEOUT = 60   # seconds
SYNTAX_TIMEOUT = 15  # seconds

_FN_RE = re.compile(r"(.+)_iter(\d+)_eval\.csv")

# Columns we rewrite; all others are preserved from the original CSV.
REWRITE_COLS = [
    "syntax_ok", "synth_ok", "simulation_pass", "sim_output_snippet",
    "area_est", "delay_est", "gate_count", "logic_depth", "dff_count",
    "warning_count", "latch_warn", "width_warn", "unconn_warn", "eval_timeout",
]


# ── Testbench index ─────────────────────────────────────────────────────────────

def build_tb_index() -> dict[str, Path]:
    """Returns task_id → Path to testbench file."""
    idx: dict[str, Path] = {}
    # RTLLM: RTLLM/{Category}/{Design}/{name}/testbench.v → RTL_{name}
    for tb in sorted(RTLLM_DIR.rglob("testbench.v")):
        task_id = f"RTL_{tb.parent.name}"
        idx[task_id] = tb
    # VerilogEval: ve_testbenches/VE_*.v
    if VE_TB_DIR.exists():
        for tb in sorted(VE_TB_DIR.glob("VE_*.v")):
            idx[tb.stem] = tb
    return idx


# ── Top-module detection ────────────────────────────────────────────────────────

def _strip_comments(code: str) -> str:
    code = re.sub(r"//[^\n]*", "", code)
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.DOTALL)
    return code


def get_top(code: str, task_id: str, source: str) -> str:
    """Corrected top-module detection (see SynthScope progress.md §4)."""
    if source == "VerilogEval":
        return "top_module"
    clean = _strip_comments(code)
    names = re.findall(r"\bmodule\s+(\w+)", clean)
    if task_id.startswith("RTL_"):
        candidate = task_id[4:]
        if candidate in names:
            return candidate
    return names[0] if names else "top"


# ── Evaluation stages ───────────────────────────────────────────────────────────

def check_syntax(v_file: str) -> bool:
    try:
        r = subprocess.run(
            [IVERILOG, "-g2012", "-t", "null", v_file],
            capture_output=True, text=True, timeout=SYNTAX_TIMEOUT,
        )
        return r.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def _parse_synth_metrics(out: str, top: str) -> dict:
    """Parse Yosys output for area/delay/gate/warning metrics."""
    nl = re.search(r"ABC:\s*netlist.*", out)
    area = delay = lev = nd = None
    if nl:
        nl_str = nl.group(0)
        area  = re.search(r"\barea\s*=\s*([\d.]+)",  nl_str)
        delay = re.search(r"\bdelay\s*=\s*([\d.]+)", nl_str)
        lev   = re.search(r"\blev\s*=\s*(\d+)",      nl_str)
        nd    = re.search(r"\bnd\s*=\s*(\d+)",       nl_str)

    stat_sec = out.split(f"=== {top} ===")[-1] if f"=== {top} ===" in out else out
    total_cells = re.search(r"(\d+)\s+cells",  stat_sec)
    dff_m       = re.search(r"(\d+)\s+\$dff",  stat_sec)

    latch_warn  = len(re.findall(r"(?i)latch\s+inferred", out))
    width_warn  = len(re.findall(r"(?i)width\s+mismatch", out))
    unconn_warn = len(re.findall(r"(?i)unconnected", out))
    warn_lines  = [l for l in out.splitlines()
                   if re.match(r"\s*Warning:", l, re.IGNORECASE)]
    warning_count = min(len(warn_lines), 9)

    return {
        "area_est":    float(area.group(1))       if area        else 0.0,
        "delay_est":   float(delay.group(1))      if delay       else 0.0,
        "logic_depth": int(lev.group(1))          if lev         else 0,
        "node_count":  int(nd.group(1))           if nd          else 0,
        "gate_count":  int(total_cells.group(1))  if total_cells else 0,
        "dff_count":   int(dff_m.group(1))        if dff_m       else 0,
        "warning_count": warning_count,
        "latch_warn":  latch_warn,
        "width_warn":  width_warn,
        "unconn_warn": unconn_warn,
    }


def run_synthesis(code: str, top: str) -> tuple[dict | None, bool]:
    """
    Run Yosys generic synthesis.
    Returns (metrics_dict, timed_out).  metrics_dict is None on failure.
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
            capture_output=True, text=True, timeout=SYNTH_TIMEOUT,
        )
        if r.returncode != 0:
            return None, False
        out = r.stdout + r.stderr
        metrics = _parse_synth_metrics(out, top)
        if metrics["area_est"] <= 0:
            return None, False
        return metrics, False
    except subprocess.TimeoutExpired:
        return None, True
    finally:
        os.unlink(v_file)


def run_simulation(code: str, tb_path: Path) -> tuple[bool, str]:
    """iverilog compile + vvp simulate. Returns (passed, snippet)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        design_file = os.path.join(tmpdir, "design.v")
        sim_bin     = os.path.join(tmpdir, "sim_out")
        with open(design_file, "w") as f:
            f.write(code)
        cr = subprocess.run(
            [IVERILOG, "-g2012", "-o", sim_bin, design_file, str(tb_path)],
            capture_output=True, text=True, timeout=30,
        )
        if cr.returncode != 0:
            return False, cr.stderr[:300]
        try:
            sr = subprocess.run(
                [VVP, sim_bin], capture_output=True, text=True, timeout=SIM_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return False, "SIM_TIMEOUT"
        out = sr.stdout + sr.stderr
        passed = "Your Design Passed" in out or "Mismatches: 0 in" in out
        return passed, out[:400]


# ── Per-row worker ──────────────────────────────────────────────────────────────

def eval_row(args: tuple) -> dict:
    """
    Re-evaluate one row.  Returns a dict with updated metric columns.
    Preserves non-rewritten columns from the original row.
    """
    row, tb_index = args
    task_id = str(row.get("task_id", ""))
    source  = str(row.get("source", ""))
    code    = str(row.get("extracted_design", "") or "").strip()

    result = dict(row)
    result.update({
        "syntax_ok":          False,
        "synth_ok":           False,
        "simulation_pass":    False,
        "sim_output_snippet": "",
        "area_est":           0.0,
        "delay_est":          0.0,
        "gate_count":         0,
        "logic_depth":        0,
        "dff_count":          0,
        "warning_count":      0,
        "latch_warn":         0,
        "width_warn":         0,
        "unconn_warn":        0,
        "eval_timeout":       False,
    })

    if not code:
        return result

    top = get_top(code, task_id, source)

    with tempfile.NamedTemporaryFile(suffix=".v", mode="w", delete=False) as f:
        f.write(code)
        v_file = f.name

    try:
        # 1. Syntax check
        if not check_syntax(v_file):
            return result
        result["syntax_ok"] = True

        # 2. Synthesis
        metrics, timed_out = run_synthesis(code, top)
        result["eval_timeout"] = timed_out
        if metrics is None:
            return result
        result["synth_ok"] = True
        result.update(metrics)

        # 3. Simulation
        tb_path = tb_index.get(task_id)
        if tb_path is not None:
            sim_pass, snippet = run_simulation(code, tb_path)
            result["simulation_pass"]    = sim_pass
            result["sim_output_snippet"] = snippet

    finally:
        os.unlink(v_file)

    return result


# ── Main ────────────────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--models", nargs="*",
        help="Model slugs to re-evaluate (e.g. gpt54 gpt54pro). "
             "Default: all models in eval_results/.",
    )
    p.add_argument("--workers", type=int, default=32)
    p.add_argument("--dry-run", action="store_true",
                   help="Print what would happen without writing files.")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    # Build testbench index
    tb_index = build_tb_index()
    n_rtl = sum(1 for k in tb_index if k.startswith("RTL_"))
    n_ve  = sum(1 for k in tb_index if k.startswith("VE_"))
    print(f"Testbenches: {n_rtl} RTLLM + {n_ve} VE  (VE dir: {VE_TB_DIR})")
    if n_ve == 0:
        print(f"  [WARN] No VE testbenches found at {VE_TB_DIR}. "
              f"VerilogEval simulation will be skipped.")

    # Discover eval CSVs
    all_csvs = sorted(glob.glob(str(EVAL_DIR / "*_iter*_eval.csv")))
    target_csvs: list[tuple[Path, str, int]] = []
    for f in all_csvs:
        m = _FN_RE.match(Path(f).name)
        if not m:
            continue
        model_key, iter_num = m.group(1), int(m.group(2))
        if args.models and model_key not in args.models:
            continue
        target_csvs.append((Path(f), model_key, iter_num))

    if not target_csvs:
        print("No matching eval CSVs found.")
        return

    print(f"Target CSVs: {len(target_csvs)}")
    total_rows = 0
    for csv_path, _, _ in target_csvs:
        df = pd.read_csv(csv_path, usecols=["task_id"])
        total_rows += len(df)
    print(f"Total rows to re-evaluate: {total_rows}")

    if args.dry_run:
        print("[DRY RUN] No files will be written.")
        return

    # Backup original CSVs
    BACKUP_DIR.mkdir(exist_ok=True)
    for csv_path, _, _ in target_csvs:
        dst = BACKUP_DIR / csv_path.name
        if not dst.exists():
            shutil.copy2(csv_path, dst)
            print(f"  Backed up → {dst.name}")

    # Re-evaluate each CSV
    for csv_path, model_key, iter_num in target_csvs:
        print(f"\n{'='*60}")
        print(f"Re-evaluating: {csv_path.name}")

        df = pd.read_csv(csv_path)
        rows = df.to_dict("records")
        worker_args = [(row, tb_index) for row in rows]
        results: list[dict] = [{}] * len(rows)

        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            fut_to_idx = {ex.submit(eval_row, a): i
                          for i, a in enumerate(worker_args)}
            for fut in tqdm(as_completed(fut_to_idx), total=len(fut_to_idx),
                            desc=f"{model_key}_iter{iter_num}"):
                idx = fut_to_idx[fut]
                try:
                    results[idx] = fut.result()
                except Exception as exc:
                    print(f"  Row {idx} failed: {exc}")
                    results[idx] = rows[idx]

        # Rebuild DataFrame preserving column order
        out_df = pd.DataFrame(results, columns=df.columns.tolist())
        out_df.to_csv(csv_path, index=False)

        # Print summary
        n_syn  = out_df["syntax_ok"].sum()
        n_syn2 = out_df["synth_ok"].sum()
        n_sim  = out_df["simulation_pass"].sum()
        n_to   = out_df.get("eval_timeout", pd.Series(dtype=bool)).sum()
        n      = len(out_df)
        print(f"  syntax_ok  : {n_syn}/{n}  ({100*n_syn/n:.1f}%)")
        print(f"  synth_ok   : {n_syn2}/{n}  ({100*n_syn2/n:.1f}%)")
        print(f"  sim_pass   : {n_sim}/{n}  ({100*n_sim/n:.1f}%)")
        print(f"  timeout    : {n_to}/{n}")

    print("\n\nDone. Now run:")
    print("  conda run -n graph python scripts/detect_synth_subtypes.py "
          "--models gpt54 gpt54pro --append --workers 64")
    print("  conda run -n graph python scripts/tech_ablation.py "
          "--models gpt54 gpt54pro --append --workers 64")
    print("  conda run -n graph python scripts/patch_ablation_missing.py --workers 32")
    print("  conda run -n graph python scripts/run_all.py")


if __name__ == "__main__":
    main()
