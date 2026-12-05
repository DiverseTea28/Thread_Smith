#!/usr/bin/env bash
# ThreadSmith Shirts LoRA, start to finish on the rented GPU machine.
#   bash run_shirts.sh trial   -> small trial set (30 models), 200 steps per stage: checks everything works (~1-2 h)
#   bash run_shirts.sh full    -> full training set: shape LoRAs (ss, shape512, shape1024)
#   bash run_shirts.sh test    -> base vs LoRA side by side on the locked test set
# Upload ThreadSmith_Shirts_lora_data.zip to /workspace/data first (unzip happens here).
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WS="${WORKSPACE:-/workspace}"; DATA="$WS/data"; RUNS="$WS/runs"
export PIXAL3D_REPO="$WS/Pixal3D"
MODE="${1:-trial}"
mkdir -p "$DATA" "$RUNS"
if [ ! -d "$DATA/ThreadSmith_Shirts" ]; then
  unzip -q "$DATA/ThreadSmith_Shirts_lora_data.zip" -d "$DATA"
fi
case "$MODE" in
  trial) SET=ThreadSmith_Shirts_trial; STEPS=200; TAG=trial ;;
  full)  SET=ThreadSmith_Shirts;       STEPS=${STEPS:-2000}; TAG=v1 ;;
  test)  bash "$HERE/prepare_data.sh" "$DATA/ThreadSmith_Shirts_test" shape
         python "$HERE/compare_test.py" --test "$DATA/ThreadSmith_Shirts_test" --loras "$RUNS/shirts_v1" --out "$RUNS/shirts_v1_compare"
         exit 0 ;;
  *) echo "Use: trial | full | test"; exit 1 ;;
esac
bash "$HERE/prepare_data.sh" "$DATA/$SET" shape
for STAGE in ss shape512 shape1024; do
  python "$HERE/train_lora.py" --stage $STAGE --data "ThreadSmith_Shirts=$DATA/$SET" \
      --out "$RUNS/shirts_${TAG}/$STAGE" --steps $STEPS --rank 32 --lr 1e-4 \
      --save-every $(( STEPS / 4 )) --sample-every $(( STEPS / 4 ))
done
mkdir -p "$RUNS/shirts_${TAG}/download"
cp "$RUNS"/shirts_${TAG}/*/lora_*.safetensors "$RUNS"/shirts_${TAG}/*/lora_info.json "$RUNS/shirts_${TAG}/download/" 2>/dev/null || true
for s in ss shape512 shape1024; do cp "$RUNS/shirts_${TAG}/$s/lora_info.json" "$RUNS/shirts_${TAG}/download/lora_info_$s.json"; done
echo; echo "LoRA files to download: $RUNS/shirts_${TAG}/download/"
ls -lh "$RUNS/shirts_${TAG}/download/"
