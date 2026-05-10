"""
Generate task_manifest.csv — the single source of truth for task identity.

Columns:
    task_id     canonical task identifier
    source      dataset origin (VerilogEval / RTLLM)
    eval_row    1-based canonical position
    category    hardware design category

The canonical order is taken from claude35sonnet_iter1_eval.csv, which was
the reference file used when CATEGORY_MAPPING was originally written.
Row-number → category assignment is done once here; all other scripts should
join on task_id instead of re-deriving from row numbers.

Output:  <BASE_DIR>/task_manifest.csv

Run:
    conda run -n graph python scripts/build_manifest.py
"""

import os
import sys
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from config import BASE_DIR, EVAL_DIR, CATEGORY_MAPPING

# ── Reference file: the one the row-number mapping was built against ──────
REFERENCE_ITER1 = EVAL_DIR / "claude35sonnet_iter1_eval.csv"

if not REFERENCE_ITER1.exists():
    raise FileNotFoundError(f"Reference file not found: {REFERENCE_ITER1}")

ref = pd.read_csv(REFERENCE_ITER1, usecols=["task_id", "source"])

# ── Build row_num -> category (1-based) ──────────────────────────────────
row_to_cat = {
    rn: cat
    for cat, rows in CATEGORY_MAPPING.items()
    for rn in rows
}

unmapped = [i + 1 for i in range(len(ref)) if (i + 1) not in row_to_cat]
if unmapped:
    print(f"[WARN] {len(unmapped)} rows have no category: {unmapped}")

# ── Assemble manifest ─────────────────────────────────────────────────────
manifest = ref.copy()
manifest.insert(0, "eval_row", range(1, len(ref) + 1))
manifest["category"] = manifest["eval_row"].map(row_to_cat)

# ── Sanity checks ─────────────────────────────────────────────────────────
assert manifest["task_id"].is_unique, "task_id is not unique — fix source data!"
n_missing_cat = manifest["category"].isna().sum()
if n_missing_cat:
    print(f"[WARN] {n_missing_cat} tasks have no category after mapping")

print(f"[build_manifest] {len(manifest)} tasks")
print(manifest["source"].value_counts().to_string())
print(manifest["category"].value_counts().to_string())

# ── Write ─────────────────────────────────────────────────────────────────
out_path = BASE_DIR / "task_manifest.csv"
manifest.to_csv(out_path, index=False)
print(f"\n[build_manifest] saved {out_path}")


if __name__ == "__main__":
    pass  # top-level code runs on import too; keep this clean
