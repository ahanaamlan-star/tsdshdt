#!/usr/bin/env bash
# Reproduce every result in RESULTS/ (about 25-35 minutes on 2 cores). Output of each step is saved under RESULTS/<suite>/.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/backend:$PWD"
SEEDS="${SEEDS:-30}"
for suite in ablation ablation_equal_detection ablation_noattack attacks ckpt_interval retention partition event_rate density devices replay_constrained trust_weights; do
  python3 -m experiments.run --suite "$suite" --seeds "$SEEDS"
done
python3 -m experiments.calibrate
python3 -m experiments.detector
python3 -m experiments.scaling
python3 -m experiments.live_run --seeds "${LIVE_SEEDS:-3}"
python3 -m experiments.paper_tables
