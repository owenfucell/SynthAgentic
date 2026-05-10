#!/usr/bin/env python3
"""
resynth_golden_nangate45.py

Re-synthesize all golden reference designs (full_baseline_stats/) with the
NangateOpenCellLibrary (45 nm) and write ng45_area_est / ng45_delay_est
columns into scripts/data/golden_reference.csv.

Run once before the main analysis pipeline to populate nangate45 values.

Usage:
    conda run -n graph python scripts/resynth_golden_nangate45.py
    conda run -n graph python scripts/resynth_golden_nangate45.py --workers 64 --force
"""

import os
import re
import argparse
import subprocess
import tempfile
import pandas as pd
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
from tqdm import tqdm

BASE_DIR         = Path(__file__).resolve().parent.parent
BASELINE_CSV     = BASE_DIR / "scripts" / "data" / "golden_reference.csv"
GOLDEN_DIR       = BASE_DIR / "full_baseline_stats"
NANGATE45_LIB    = str(BASE_DIR / "Tech" / "nangate" / "NangateOpenCellLibrary_typical.lib")
YOSYS            = os.environ.get("YOSYS", "yosys")
SYNTH_TIMEOUT    = 120


def get_top(code: str, task_id: str) -> str:
    """Determine synthesizable top module name."""
    if task_id.startswith("VE_"):
        return "top_module"
    # RTL_* tasks: first module name in the file
    clean = re.sub(r"//[^\n]*", "", code)
    clean = re.sub(r"/\*.*?\*/", "", clean, flags=re.DOTALL)
    m = re.search(r"\bmodule\s+(\w+)", clean)
    return m.group(1) if m else "top"


def synth_nangate45(v_file: str, top: str) -> dict:
    """Run Yosys synthesis with nangate45. Returns {area_est, delay_est} or {area_est:0, delay_est:0}."""
    abc_cmd  = (f"dfflibmap -liberty {NANGATE45_LIB}; "
                f"abc -liberty {NANGATE45_LIB} -script +strash;map;print_stats;")
    stat_cmd = f"stat -liberty {NANGATE45_LIB};"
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
            capture_output=True, text=True, timeout=SYNTH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return {"ng45_area_est": None, "ng45_delay_est": None}

    if r.returncode != 0:
        return {"ng45_area_est": 0.0, "ng45_delay_est": 0.0}

    out = r.stdout + r.stderr
    nl = re.search(r"ABC:\s*netlist.*", out)
    area = delay = None
    if nl:
        nl_str = nl.group(0)
        area  = re.search(r"\barea\s*=\s*([\d.]+)",  nl_str)
        delay = re.search(r"\bdelay\s*=\s*([\d.]+)", nl_str)

    area_val  = float(area.group(1))  if area  else 0.0
    delay_val = float(delay.group(1)) if delay else 0.0
    return {"ng45_area_est": area_val, "ng45_delay_est": delay_val}


def process_task(args) -> dict:
    """Worker: synthesize one golden design with nangate45."""
    task_id, v_path = args
    try:
        code = Path(v_path).read_text()
        top  = get_top(code, task_id)
        with tempfile.NamedTemporaryFile(suffix=".v", mode="w", delete=False) as f:
            f.write(code)
            v_file = f.name
        try:
            result = synth_nangate45(v_file, top)
        finally:
            os.unlink(v_file)
        return {"task_id": task_id, **result}
    except Exception as e:
        return {"task_id": task_id, "ng45_area_est": None, "ng45_delay_est": None,
                "_error": str(e)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=64)
    parser.add_argument("--force", action="store_true",
                        help="Re-synthesize even if ng45_area_est already exists")
    args = parser.parse_args()

    baseline = pd.read_csv(BASELINE_CSV)

    # Skip if already done (unless --force)
    if "ng45_area_est" in baseline.columns and not args.force:
        already = baseline["ng45_area_est"].notna().sum()
        print(f"ng45_area_est already present ({already}/{len(baseline)} populated). "
              "Use --force to re-run.")
        return

    # Build task list: all synth_ok rows that have a corresponding .v file
    tasks = []
    missing_files = []
    for _, row in baseline.iterrows():
        task_id = row["task_id"]
        v_path  = GOLDEN_DIR / f"{task_id}.v"
        if v_path.exists():
            tasks.append((task_id, str(v_path)))
        else:
            missing_files.append(task_id)

    if missing_files:
        print(f"[WARN] {len(missing_files)} tasks have no .v file: {missing_files[:5]}")
    print(f"Synthesizing {len(tasks)} golden designs with nangate45 | workers={args.workers}")

    results = {}
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(process_task, t): t[0] for t in tasks}
        for fut in tqdm(as_completed(futs), total=len(futs), desc="Golden designs"):
            rec = fut.result()
            results[rec["task_id"]] = rec

    # Write results back to baseline
    baseline["ng45_area_est"]  = baseline["task_id"].map(
        lambda t: results.get(t, {}).get("ng45_area_est", None)
    )
    baseline["ng45_delay_est"] = baseline["task_id"].map(
        lambda t: results.get(t, {}).get("ng45_delay_est", None)
    )

    ok      = (baseline["ng45_area_est"] > 0).sum()
    failed  = (baseline["ng45_area_est"] == 0).sum()
    timeout = baseline["ng45_area_est"].isna().sum()
    print(f"\nResults: {ok} success / {failed} failed (area=0) / {timeout} timeout/missing")

    baseline.to_csv(BASELINE_CSV, index=False)
    print(f"Saved → {BASELINE_CSV}")


if __name__ == "__main__":
    main()
