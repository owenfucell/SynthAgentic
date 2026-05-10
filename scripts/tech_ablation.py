#!/usr/bin/env python3
"""
Tech Library Ablation Study
Re-synthesizes LLM-generated Verilog designs with different tech libraries
and compares area/delay metrics to show ranking robustness.

Usage:
    conda run -n graph python scripts/tech_ablation.py              # all models, all iters
    conda run -n graph python scripts/tech_ablation.py --iters iter1
    conda run -n graph python scripts/tech_ablation.py --models gpt4o20241120 gpt5
    conda run -n graph python scripts/tech_ablation.py --workers 64
"""

import os
import re
import subprocess
import tempfile
import argparse
import pandas as pd
import numpy as np
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
from tqdm import tqdm

# ── Paths (derived from this file's location: scripts/ → project root) ────────
BASE_DIR    = Path(__file__).resolve().parent.parent
EVAL_DIR    = BASE_DIR / "eval_results"
TECH_DIR    = BASE_DIR / "Tech"
YOSYS       = os.environ.get("YOSYS", "yosys")
OUTPUT_DIR  = Path(__file__).resolve().parent / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

TECH_LIBS = {
    "generic":    None,
    "nangate45":  str(TECH_DIR / "nangate/NangateOpenCellLibrary_typical.lib"),
    "ihp_sg13g2": str(TECH_DIR / "ihp-sg13g2/sg13g2_stdcell_typ_1p20V_25C.lib"),
    "osu035":     str(TECH_DIR / "osu035/osu035_stdcells.lib"),
}

# ── Synthesis (runs in subprocess worker) ─────────────────────────────────────

def get_top(code: str, source: str) -> str:
    if source == "VerilogEval":
        return "top_module"
    m = re.search(r"module\s+(\w+)", code)
    return m.group(1) if m else "top"


def synth_one(v_file: str, top: str, lib_path) -> dict | None:
    """Single Yosys run. lib_path=None → generic gate flow."""
    if lib_path is None:
        abc_cmd = "abc -g gates -dff -script +strash;map;print_stats;"
        stat_cmd = "stat;"
    else:
        abc_cmd = (f"dfflibmap -liberty {lib_path}; "
                   f"abc -liberty {lib_path} -script +strash;map;print_stats;")
        stat_cmd = f"stat -liberty {lib_path};"

    script = (
        f"read_verilog -sv {v_file}; "
        f"hierarchy -check -top {top}; "
        f"proc; opt; flatten; opt; "
        f"synth -noalumacc -top {top}; "
        f"{abc_cmd} "
        f"{stat_cmd}"
    )

    try:
        r = subprocess.run(
            [YOSYS, "-p", script],
            capture_output=True, text=True, timeout=60
        )
    except subprocess.TimeoutExpired:
        return None

    if r.returncode != 0:
        return None

    out = r.stdout + r.stderr

    # Extract from "ABC: netlist ... area = X  delay = X  lev = X  nd = X"
    nl_match = re.search(r"ABC:\s*netlist.*", out)
    if nl_match:
        nl = nl_match.group(0)
        area  = re.search(r"\barea\s*=\s*([\d\.]+)", nl)
        delay = re.search(r"\bdelay\s*=\s*([\d\.]+)", nl)
        lev   = re.search(r"\blev\s*=\s*(\d+)", nl)
        nd    = re.search(r"\bnd\s*=\s*(\d+)", nl)
    else:
        area = delay = lev = nd = None

    # gate count from stat section
    stat_sec = out.split(f"=== {top} ===")[-1] if f"=== {top} ===" in out else out
    total_cells = re.search(r"(\d+)\s+cells", stat_sec)

    return {
        "area_est":    float(area.group(1))  if area  else 0.0,
        "delay_est":   float(delay.group(1)) if delay else 0.0,
        "logic_depth": int(lev.group(1))     if lev   else 0,
        "node_count":  int(nd.group(1))      if nd    else 0,
        "gate_count":  int(total_cells.group(1)) if total_cells else 0,
    }


def process_row(args):
    """Worker function: synthesize one design with all 4 tech libs."""
    model_iter, task_id, source, code = args
    top = get_top(code, source)

    rec = {"model_iter": model_iter, "task_id": task_id, "source": source}

    with tempfile.NamedTemporaryFile(suffix=".v", mode="w", delete=False) as f:
        f.write(code)
        v_file = f.name

    try:
        for lib_name, lib_path in TECH_LIBS.items():
            res = synth_one(v_file, top, lib_path)
            for k in ("area_est", "delay_est", "logic_depth", "node_count", "gate_count"):
                rec[f"{lib_name}_{k}"] = res[k] if res else None
    finally:
        os.unlink(v_file)

    return rec


# ── Main ablation ─────────────────────────────────────────────────────────────

def collect_tasks(csv_files):
    tasks = []
    for csv_path in csv_files:
        df = pd.read_csv(csv_path)
        model_iter = csv_path.stem
        for _, row in df[df["synth_ok"] == True].iterrows():
            tasks.append((
                model_iter,
                row["task_id"],
                row["source"],
                row["extracted_design"],
            ))
    return tasks


def run_ablation(csv_files, output_csv: Path, workers: int,
                 append: bool = False, model_filter: list[str] | None = None):
    tasks = collect_tasks(csv_files)
    print(f"Total synthesis jobs: {len(tasks)} designs × {len(TECH_LIBS)} libs "
          f"= {len(tasks) * len(TECH_LIBS)} Yosys calls  |  workers={workers}")

    records = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(process_row, t): t for t in tasks}
        for fut in tqdm(as_completed(futs), total=len(futs), desc="Designs"):
            try:
                records.append(fut.result())
            except Exception as e:
                t = futs[fut]
                print(f"  ERROR {t[0]}/{t[1]}: {e}")

    df = pd.DataFrame(records)

    if append and output_csv.exists():
        existing = pd.read_csv(output_csv)
        # Remove stale rows for models being re-processed (idempotent)
        if model_filter:
            existing = existing[
                ~existing["model_iter"].str.extract(r'^(.+)_iter\d+_eval$')[0]
                  .isin(model_filter)
            ]
        df = pd.concat([existing, df], ignore_index=True)
        df.to_csv(output_csv, index=False)
        print(f"\nAppended; total {len(df)} rows → {output_csv}")
    else:
        df.to_csv(output_csv, index=False)
        print(f"\nSaved {len(df)} rows → {output_csv}")
    return df


def report_correlations(df: pd.DataFrame):
    from scipy.stats import spearmanr

    libs    = list(TECH_LIBS.keys())
    metrics = ["area_est", "delay_est", "gate_count"]

    for metric in metrics:
        cols = [f"{lib}_{metric}" for lib in libs]
        sub  = df[cols].dropna()
        print(f"\n── Spearman ρ for {metric} (n={len(sub)}) ──")
        print(f"{'':15s}", end="")
        for lib in libs:
            print(f"{lib:>14s}", end="")
        print()
        for lib_a in libs:
            print(f"{lib_a:15s}", end="")
            for lib_b in libs:
                if len(sub) >= 5:
                    rho, _ = spearmanr(sub[f"{lib_a}_{metric}"],
                                       sub[f"{lib_b}_{metric}"])
                    print(f"{rho:>14.4f}", end="")
                else:
                    print(f"{'N/A':>14s}", end="")
            print()

    # Per-model summary: mean Spearman ρ between tech libs for area
    print("\n── Per-model mean Spearman ρ (area, real libs only, n≥10) ──")
    real_libs = [l for l in libs if l != "generic"]
    area_cols = [f"{l}_area_est" for l in real_libs]
    for model, grp in df.groupby("model_iter"):
        sub = grp[area_cols].dropna()
        if len(sub) < 10:
            continue
        rhos = []
        for i, la in enumerate(real_libs):
            for lb in real_libs[i+1:]:
                from scipy.stats import spearmanr
                rho, _ = spearmanr(sub[f"{la}_area_est"], sub[f"{lb}_area_est"])
                rhos.append(rho)
        print(f"  {model:40s}  ρ̄={np.mean(rhos):.4f}  n={len(sub)}")

    # Synthesis pass rates
    print("\n── Synthesis success rate per tech lib (all designs) ──")
    for lib in libs:
        col = f"{lib}_area_est"
        if col in df.columns:
            ok = df[col].notna().sum()
            print(f"  {lib:15s}: {ok}/{len(df)} ({100*ok/len(df):.1f}%)")


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Tech library ablation study")
    parser.add_argument("--models", nargs="*",
                        help="Subset of model prefixes. Default: all.")
    parser.add_argument("--iters", nargs="*",
                        help="Iteration suffixes (e.g. iter1 iter2). Default: all.")
    parser.add_argument("--output", default=str(OUTPUT_DIR / "tech_ablation_results.csv"))
    parser.add_argument("--workers", type=int, default=64,
                        help="Parallel workers (default: 64)")
    parser.add_argument("--append", action="store_true",
                        help="Append results to existing CSV instead of overwriting. "
                             "Rows for the selected models are removed first (idempotent).")
    args = parser.parse_args()

    all_csvs = sorted(EVAL_DIR.glob("*_eval.csv"))
    if args.models:
        all_csvs = [p for p in all_csvs
                    if any(p.name.startswith(m) for m in args.models)]
    if args.iters:
        all_csvs = [p for p in all_csvs
                    if any(f"_{it}_" in p.name for it in args.iters)]

    print(f"Processing {len(all_csvs)} CSV files  |  tech libs: {list(TECH_LIBS.keys())}")

    df = run_ablation(all_csvs, Path(args.output), args.workers, append=args.append,
                      model_filter=args.models)
    report_correlations(df)


if __name__ == "__main__":
    main()
