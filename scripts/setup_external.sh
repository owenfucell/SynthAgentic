#!/usr/bin/env bash
# Download external dependencies (benchmarks + tech libraries + raw eval data)
# that SynthAgentic needs but does not vendor.
#
# Usage:
#   bash scripts/setup_external.sh
#
# The script is idempotent — re-running skips already-downloaded items.

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

HF_DATASET_REPO="KSU-HW-SEC/SynthAgentic-Eval"   # HuggingFace dataset (eval_results, golden_reference, inference_log, baselines)
RTLLM_REPO="https://github.com/hkust-zhiyao/RTLLM.git"
RTLLM_REF="main"

echo "[setup] working dir: $ROOT"

# 1. RTLLM benchmark
if [ ! -d RTLLM ]; then
  echo "[setup] cloning RTLLM …"
  git clone --depth 1 --branch "$RTLLM_REF" "$RTLLM_REPO" RTLLM
else
  echo "[setup] RTLLM already present, skipping"
fi

# 2. HuggingFace data archive
#    Requires `huggingface_hub` (pip install huggingface_hub) or git-lfs.
if [ ! -d eval_results ] || [ ! -f scripts/data/golden_reference.csv ]; then
  echo "[setup] fetching evaluation data from HuggingFace ($HF_DATASET_REPO) …"
  if command -v huggingface-cli >/dev/null 2>&1; then
    huggingface-cli download "$HF_DATASET_REPO" --repo-type=dataset --local-dir .hf_data
  else
    echo "[setup] huggingface-cli not found — install with: pip install huggingface_hub"
    echo "[setup] or clone manually: git clone https://huggingface.co/datasets/$HF_DATASET_REPO .hf_data"
    exit 1
  fi
  # Layout produced inside .hf_data:
  #   eval_results/                → eval_results/
  #   full_baseline_stats/         → full_baseline_stats/
  #   scripts/data/                → scripts/data/
  for d in eval_results full_baseline_stats; do
    [ -d ".hf_data/$d" ] && rsync -a ".hf_data/$d/" "$d/"
  done
  mkdir -p scripts/data
  [ -d .hf_data/scripts/data ] && rsync -a .hf_data/scripts/data/ scripts/data/
  rm -rf .hf_data
fi

# 3. Standard-cell libraries (Nangate45 + IHP SG13G2 + OSU 0.35)
mkdir -p Tech
if [ ! -d Tech/nangate ]; then
  echo "[setup] downloading Nangate45 open cell library …"
  git clone --depth 1 https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts.git /tmp/orfs_ng45 || true
  if [ -d /tmp/orfs_ng45/flow/platforms/nangate45 ]; then
    mkdir -p Tech/nangate
    cp /tmp/orfs_ng45/flow/platforms/nangate45/lib/NangateOpenCellLibrary_typical.lib Tech/nangate/ 2>/dev/null || \
      echo "[setup] WARNING: NangateOpenCellLibrary_typical.lib not found at expected path; populate Tech/nangate/ manually."
    rm -rf /tmp/orfs_ng45
  fi
fi
if [ ! -d Tech/ihp-sg13g2 ]; then
  echo "[setup] cloning IHP SG13G2 PDK …"
  git clone --depth 1 https://github.com/IHP-GmbH/IHP-Open-PDK.git /tmp/ihp_pdk || true
  if [ -d /tmp/ihp_pdk/ihp-sg13g2 ]; then
    cp -r /tmp/ihp_pdk/ihp-sg13g2 Tech/
    rm -rf /tmp/ihp_pdk
  fi
fi
if [ ! -d Tech/osu035 ]; then
  echo "[setup] OSU 0.35um library: please download from https://vlsiarch.ecen.okstate.edu/flows/MOSIS_SCMOS/ and extract to Tech/osu035/"
fi

echo ""
echo "[setup] done. To verify, run:"
echo "  conda run -n graph python scripts/run_all.py --help"
