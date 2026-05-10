#!/usr/bin/env python3
"""
fix_rerun_ok.py

Patches eval CSVs for rows that were incorrectly marked synth_ok=False
due to wrong top-module detection in the original evaluation pipeline.

For each row tagged rerun_ok in synth_failure_subtypes.csv:
  1. Re-synthesize with the correct top module (Yosys).
  2. If synthesis passes, re-run behavioral simulation (iverilog + vvp).
  3. Overwrite synth_ok, area_est, delay_est, gate_count, logic_depth,
     dff_count, warning_count, latch_warn, width_warn, unconn_warn,
     simulation_pass, sim_output_snippet in the source eval CSV.

Backups are written to eval_results_backup/ before any file is modified.

Usage:
    conda run -n graph python scripts/fix_rerun_ok.py
    conda run -n graph python scripts/fix_rerun_ok.py --dry-run
    conda run -n graph python scripts/fix_rerun_ok.py --workers 64
"""

import os
import re
import glob
import shutil
import argparse
import subprocess
import tempfile
import pandas as pd
import numpy as np
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
from tqdm import tqdm

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR   = Path(__file__).resolve().parent.parent
EVAL_DIR   = BASE_DIR / "eval_results"
BACKUP_DIR = BASE_DIR / "eval_results_backup"
RTLLM_DIR  = BASE_DIR / "RTLLM"
SUBTYPES_CSV = Path(__file__).resolve().parent / "output" / "synth_failure_subtypes.csv"

YOSYS         = os.environ.get("YOSYS", "yosys")
IVERILOG      = "iverilog"
VVP           = "vvp"
SIM_TIMEOUT   = 30   # seconds
SYNTH_TIMEOUT = 60   # seconds

_FN_RE = re.compile(r"(.+)_iter(\d+)_eval\.csv")


# ── Testbench index ────────────────────────────────────────────────────────────

def build_tb_index() -> dict[str, Path]:
    """task_id → Path to testbench.v.  Only covers RTLLM tasks."""
    idx: dict[str, Path] = {}
    for tb in sorted(RTLLM_DIR.rglob("testbench.v")):
        task_name = tb.parent.name          # e.g. "adder_16bit"
        task_id   = f"RTL_{task_name}"     # e.g. "RTL_adder_16bit"
        idx[task_id] = tb
    return idx


# ── Top-module detection (same logic as detect_synth_subtypes.py) ──────────────

def _strip_comments(code: str) -> str:
    code = re.sub(r"//[^\n]*", "", code)
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.DOTALL)
    return code


def get_top(code: str, task_id: str) -> str:
    clean = _strip_comments(code)
    if task_id.startswith("RTL_"):
        candidate = task_id[4:]
        if re.search(r"\bmodule\s+" + re.escape(candidate) + r"\b", clean):
            return candidate
    m = re.search(r"\bmodule\s+(\w+)", clean)
    return m.group(1) if m else "top"


# ── Synthesis ─────────────────────────────────────────────────────────────────

def _parse_synth_metrics(out: str, top: str) -> dict:
    """Parse Yosys output for area/delay/gate metrics."""
    # ABC netlist line: "ABC: netlist ... area = X  delay = X  lev = X  nd = X"
    nl = re.search(r"ABC:\s*netlist.*", out)
    area = delay = lev = nd = None
    if nl:
        nl_str = nl.group(0)
        area  = re.search(r"\barea\s*=\s*([\d.]+)",  nl_str)
        delay = re.search(r"\bdelay\s*=\s*([\d.]+)", nl_str)
        lev   = re.search(r"\blev\s*=\s*(\d+)",      nl_str)
        nd    = re.search(r"\bnd\s*=\s*(\d+)",       nl_str)

    stat_sec = out.split(f"=== {top} ===")[-1] if f"=== {top} ===" in out else out
    total_cells = re.search(r"(\d+)\s+cells", stat_sec)
    dff_m = re.search(r"(\d+)\s+\$dff", stat_sec)

    # Warning counts
    latch_warn  = len(re.findall(r"(?i)latch\s+inferred", out))
    width_warn  = len(re.findall(r"(?i)width\s+mismatch", out))
    unconn_warn = len(re.findall(r"(?i)unconnected", out))
    warn_lines  = [l for l in out.splitlines()
                   if re.match(r"\s*Warning:", l, re.IGNORECASE)]
    # Normalised warning_count (same scale as original eval: count distinct warn types)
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


def run_synthesis(code: str, top: str) -> dict | None:
    """
    Run Yosys.  Returns metrics dict on success, None on failure/timeout.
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
            return None
        out = r.stdout + r.stderr
        metrics = _parse_synth_metrics(out, top)
        # Require positive area to confirm synthesis actually produced gates
        if metrics["area_est"] <= 0:
            return None
        return metrics
    except subprocess.TimeoutExpired:
        return None
    finally:
        os.unlink(v_file)


# ── Simulation ─────────────────────────────────────────────────────────────────

def run_simulation(code: str, tb_path: Path) -> tuple[bool, str]:
    """
    Compile design + testbench with iverilog, run with vvp.
    Returns (simulation_pass, sim_output_snippet).
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        design_file = os.path.join(tmpdir, "design.v")
        sim_bin     = os.path.join(tmpdir, "sim_out")

        with open(design_file, "w") as f:
            f.write(code)

        # Compile
        compile_r = subprocess.run(
            [IVERILOG, "-g2012", "-o", sim_bin, design_file, str(tb_path)],
            capture_output=True, text=True, timeout=30,
        )
        if compile_r.returncode != 0:
            return False, compile_r.stderr[:300]

        # Simulate
        try:
            sim_r = subprocess.run(
                [VVP, sim_bin],
                capture_output=True, text=True, timeout=SIM_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return False, "SIM_TIMEOUT"

        out = sim_r.stdout + sim_r.stderr
        passed = "Your Design Passed" in out
        snippet = out[:400]
        return passed, snippet


# ── Per-row worker ─────────────────────────────────────────────────────────────

def process_rerun_row(args: tuple) -> dict | None:
    """
    Re-evaluate one rerun_ok row.  Returns a patch dict or None if synthesis
    still fails (shouldn't happen for rerun_ok rows, but handle defensively).
    """
    task_id, model, iter_num, code, tb_path = args
    top = get_top(code, task_id)

    synth = run_synthesis(code, top)
    if synth is None:
        return None   # Still fails — leave original values untouched

    sim_pass, snippet = run_simulation(code, tb_path)

    return {
        "task_id":   task_id,
        "model":     model,
        "iter_num":  iter_num,
        # --- corrected fields ---
        "synth_ok":            True,
        "simulation_pass":     sim_pass,
        "sim_output_snippet":  snippet,
        **synth,
    }


# ── Patch one eval CSV ─────────────────────────────────────────────────────────

def patch_csv(csv_path: Path, patches: list[dict], dry_run: bool) -> int:
    """
    Apply patches to csv_path rows matched by task_id.
    Returns number of rows updated.
    """
    df = pd.read_csv(csv_path)
    patch_cols = [
        "synth_ok", "simulation_pass", "sim_output_snippet",
        "area_est", "delay_est", "gate_count", "logic_depth", "dff_count",
        "node_count", "warning_count", "latch_warn", "width_warn", "unconn_warn",
    ]

    updated = 0
    for p in patches:
        mask = df["task_id"] == p["task_id"]
        if not mask.any():
            continue
        for col in patch_cols:
            if col in p and col in df.columns:
                df.loc[mask, col] = p[col]
        updated += int(mask.sum())

    if updated > 0 and not dry_run:
        df.to_csv(csv_path, index=False)

    return updated


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Patch eval CSVs: fix synth_ok=False rows caused by wrong "
                    "top-module detection in original evaluation pipeline."
    )
    parser.add_argument("--workers",  type=int, default=64)
    parser.add_argument("--dry-run",  action="store_true",
                        help="Report what would change without writing files")
    args = parser.parse_args()

    # ── 1. Load rerun_ok rows ──────────────────────────────────────────────────
    subtypes = pd.read_csv(SUBTYPES_CSV)
    rerun = subtypes[subtypes["rerun_ok"] == True][
        ["model", "iter_num", "task_id"]
    ].copy()
    print(f"rerun_ok rows to fix: {len(rerun)}  |  tasks: {rerun['task_id'].nunique()}")

    # ── 2. Build testbench index ───────────────────────────────────────────────
    tb_index = build_tb_index()
    missing_tb = set(rerun["task_id"].unique()) - set(tb_index.keys())
    if missing_tb:
        print(f"[WARN] No testbench found for: {sorted(missing_tb)}")

    # ── 3. Collect code from eval CSVs ────────────────────────────────────────
    tasks: list[tuple] = []
    csv_map: dict[str, Path] = {}   # "model_iterN" → csv path

    for f in sorted(glob.glob(str(EVAL_DIR / "*_iter*_eval.csv"))):
        m = _FN_RE.match(Path(f).name)
        if not m:
            continue
        model_key, iter_num = m.group(1), int(m.group(2))
        key = f"{model_key}_iter{iter_num}"
        csv_map[key] = Path(f)

        want = rerun[
            (rerun["model"] == model_key) & (rerun["iter_num"] == iter_num)
        ]
        if want.empty:
            continue

        df = pd.read_csv(f, usecols=["task_id", "extracted_design"])
        for _, row in want.iterrows():
            tid = row["task_id"]
            if tid not in tb_index:
                continue
            code_rows = df[df["task_id"] == tid]
            if code_rows.empty:
                continue
            code = code_rows.iloc[0]["extracted_design"]
            if not isinstance(code, str) or not code.strip():
                continue
            tasks.append((tid, model_key, iter_num, code, tb_index[tid]))

    print(f"Re-evaluation jobs: {len(tasks)}")

    # ── 4. Backup original eval CSVs ──────────────────────────────────────────
    affected_keys = {f"{t[1]}_iter{t[2]}" for t in tasks}
    if not args.dry_run:
        BACKUP_DIR.mkdir(exist_ok=True)
        for key in affected_keys:
            src = csv_map[key]
            dst = BACKUP_DIR / src.name
            if not dst.exists():
                shutil.copy2(src, dst)
        print(f"Backed up {len(affected_keys)} CSVs → {BACKUP_DIR}/")

    # ── 5. Parallel re-evaluation ──────────────────────────────────────────────
    patch_records: list[dict] = []
    failed_resynth = 0

    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(process_rerun_row, t): t for t in tasks}
        for fut in tqdm(as_completed(futs), total=len(futs), desc="Re-evaluating"):
            try:
                result = fut.result()
                if result is None:
                    failed_resynth += 1
                else:
                    patch_records.append(result)
            except Exception as e:
                t = futs[fut]
                print(f"  ERROR {t[1]}/iter{t[2]}/{t[0]}: {e}")
                failed_resynth += 1

    print(f"\nSuccessful re-evaluations: {len(patch_records)}")
    print(f"Still-failing re-synthesis: {failed_resynth}")

    # ── 6. Group patches by CSV and apply ─────────────────────────────────────
    # Group: key → [patch_dict, ...]
    from collections import defaultdict
    patches_by_csv: dict[str, list] = defaultdict(list)
    for p in patch_records:
        key = f"{p['model']}_iter{p['iter_num']}"
        patches_by_csv[key].append(p)

    total_rows_updated = 0
    for key, patches in patches_by_csv.items():
        csv_path = csv_map[key]
        n = patch_csv(csv_path, patches, dry_run=args.dry_run)
        total_rows_updated += n

    mode_str = "(dry-run)" if args.dry_run else ""
    print(f"\nRows updated in eval CSVs {mode_str}: {total_rows_updated}")

    # ── 7. Summary ─────────────────────────────────────────────────────────────
    sim_pass = sum(1 for p in patch_records if p["simulation_pass"])
    sim_fail = sum(1 for p in patch_records if not p["simulation_pass"])
    print(f"\nOf {len(patch_records)} re-synthesizable rows:")
    print(f"  simulation_pass = True  : {sim_pass}  ({100*sim_pass/max(len(patch_records),1):.1f}%)")
    print(f"  simulation_pass = False : {sim_fail}  ({100*sim_fail/max(len(patch_records),1):.1f}%)")
    print(f"  still synth-fail        : {failed_resynth}")


if __name__ == "__main__":
    main()
