#!/usr/bin/env python3
"""
patch_ablation_missing.py

Find synth_ok=True rows in eval_results that are missing from
tech_ablation_results.csv, re-synthesize them with nangate45, and
append the results so load_combined() has full nangate45 coverage.

These rows are typically designs that were originally marked synth_ok=False
(wrong top-module) and fixed by fix_rerun_ok.py after the main ablation ran.

Usage:
    conda run -n graph python scripts/patch_ablation_missing.py --workers 32
"""

import os
import re
import argparse
import subprocess
import tempfile
import glob
import pandas as pd
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
from tqdm import tqdm

BASE_DIR         = Path(__file__).resolve().parent.parent
EVAL_DIR         = BASE_DIR / "eval_results"
TECH_ABLATION_CSV = BASE_DIR / "scripts" / "output" / "tech_ablation_results.csv"
NANGATE45_LIB    = str(BASE_DIR / "Tech" / "nangate" / "NangateOpenCellLibrary_typical.lib")
YOSYS            = os.environ.get("YOSYS", "yosys")
FN_RE            = re.compile(r"(.+)_iter(\d+)_eval\.csv")


def get_top(code: str, source: str) -> str:
    if source == "VerilogEval":
        return "top_module"
    clean = re.sub(r"//[^\n]*", "", code)
    clean = re.sub(r"/\*.*?\*/", "", clean, flags=re.DOTALL)
    m = re.search(r"\bmodule\s+(\w+)", clean)
    return m.group(1) if m else "top"


def synth_nangate45(v_file: str, top: str) -> dict:
    abc_cmd  = (f"dfflibmap -liberty {NANGATE45_LIB}; "
                f"abc -liberty {NANGATE45_LIB} -script +strash;map;print_stats;")
    stat_cmd = f"stat -liberty {NANGATE45_LIB};"
    script = (
        f"read_verilog -sv {v_file}; "
        f"hierarchy -check -top {top}; "
        f"proc; opt; flatten; opt; "
        f"synth -noalumacc -top {top}; "
        f"{abc_cmd} {stat_cmd}"
    )
    try:
        r = subprocess.run([YOSYS, "-p", script],
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return {"nangate45_area_est": None, "nangate45_delay_est": None}
    if r.returncode != 0:
        return {"nangate45_area_est": 0.0, "nangate45_delay_est": 0.0}
    out = r.stdout + r.stderr
    nl = re.search(r"ABC:\s*netlist.*", out)
    area = delay = None
    if nl:
        nl_str = nl.group(0)
        area  = re.search(r"\barea\s*=\s*([\d.]+)",  nl_str)
        delay = re.search(r"\bdelay\s*=\s*([\d.]+)", nl_str)
    return {
        "nangate45_area_est":  float(area.group(1))  if area  else 0.0,
        "nangate45_delay_est": float(delay.group(1)) if delay else 0.0,
    }


def process_task(args) -> dict:
    model_iter, task_id, source, code = args
    top = get_top(code, source)
    with tempfile.NamedTemporaryFile(suffix=".v", mode="w", delete=False) as f:
        f.write(code); v_file = f.name
    try:
        res = synth_nangate45(v_file, top)
    finally:
        os.unlink(v_file)
    return {"model_iter": model_iter, "task_id": task_id, "source": source, **res}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=32)
    args = parser.parse_args()

    # Load existing ablation index
    abl = pd.read_csv(TECH_ABLATION_CSV, usecols=["model_iter", "task_id"])
    parsed = abl["model_iter"].str.extract(r"^(.+)_iter(\d+)_eval$")
    abl["model"]    = parsed[0]
    abl["iter_num"] = parsed[1].astype(float).astype("Int64")
    abl_set = set(zip(abl["model"], abl["iter_num"], abl["task_id"]))

    # Find missing rows
    tasks = []
    for f in sorted(glob.glob(str(EVAL_DIR / "*_iter*_eval.csv"))):
        m = FN_RE.match(Path(f).name)
        if not m:
            continue
        model_key, iter_num = m.group(1), int(m.group(2))
        df = pd.read_csv(f)
        df["simulation_pass"] = df["simulation_pass"].astype(str).str.lower().isin(
            ["true", "1", "yes"]
        )
        missing = df[
            (df["synth_ok"] == True) &
            (~df.apply(lambda r: (model_key, iter_num, r["task_id"]) in abl_set, axis=1))
        ]
        for _, row in missing.iterrows():
            code = str(row.get("extracted_design", ""))
            if not code or code == "nan":
                continue
            model_iter = f"{model_key}_iter{iter_num}_eval"
            tasks.append((model_iter, row["task_id"], row["source"], code))

    print(f"Missing from ablation: {len(tasks)} designs → re-synthesizing with nangate45")

    if not tasks:
        print("Nothing to do.")
        return

    records = []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(process_task, t): t for t in tasks}
        for fut in tqdm(as_completed(futs), total=len(futs), desc="Patch nangate45"):
            try:
                records.append(fut.result())
            except Exception as e:
                t = futs[fut]
                print(f"  ERROR {t[0]}/{t[1]}: {e}")

    new_df = pd.DataFrame(records)
    ok = (new_df["nangate45_area_est"] > 0).sum()
    failed = (new_df["nangate45_area_est"] == 0).sum()
    timeout = new_df["nangate45_area_est"].isna().sum()
    print(f"Results: {ok} success / {failed} failed / {timeout} timeout")

    # Append to tech_ablation_results.csv (other lib columns will be NaN — that's fine)
    existing = pd.read_csv(TECH_ABLATION_CSV)
    appended = pd.concat([existing, new_df], ignore_index=True)
    appended.to_csv(TECH_ABLATION_CSV, index=False)
    print(f"Appended {len(new_df)} rows → {TECH_ABLATION_CSV} (now {len(appended)} rows)")


if __name__ == "__main__":
    main()
