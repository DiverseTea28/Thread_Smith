#!/usr/bin/env bash
# One-time setup of a rented Linux GPU machine for ThreadSmith LoRA training.
# Tested target: RunPod / Vast.ai "PyTorch 2.6 + CUDA 12.4" template, Ubuntu 22.04, 1 GPU (A100/H100/L40S).
# Usage (from this folder):  bash setup_gpu_machine.sh
# Takes ~20-40 min (it compiles a few CUDA add-ons). Safe to run again.
set -eo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
WS="${WORKSPACE:-/workspace}"
cd "$WS"
echo "GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader)"
ARCH=$(python -c "import torch;c=torch.cuda.get_device_capability();print(f'{c[0]}.{c[1]}')")
echo "torch $(python -c 'import torch;print(torch.__version__)'), CUDA arch $ARCH"

apt-get update -y && apt-get install -y git wget libxrender1 libxi6 libxkbcommon-x11-0 libsm6 libxfixes3 libgl1 libjpeg-dev >/dev/null
[ -d TRELLIS.2 ] || git clone --recursive https://github.com/microsoft/TRELLIS.2
[ -d Pixal3D ]   || git clone https://github.com/TencentARC/Pixal3D
# Pin the Pixal3D version these scripts were written against (May 2026 training release).
( cd Pixal3D && git log -1 --format='Pixal3D at %h %cd' )

# 1) TRELLIS.2 base environment (no new conda env: use the template's torch)
cd "$WS/TRELLIS.2"
export TORCH_CUDA_ARCH_LIST="$ARCH"
. ./setup.sh --basic --flash-attn --nvdiffrast --nvdiffrec --cumesh --o-voxel --flexgemm
cd "$WS/Pixal3D"
# 2) Pixal3D extras
pip install -r requirements.txt
NATTEN_CUDA_ARCH="$ARCH" NATTEN_N_WORKERS="$(nproc)" pip install natten==0.21.0 --no-build-isolation
pip install https://github.com/LDYang694/Storages/releases/download/20260430/utils3d-0.0.2-py3-none-any.whl
# 3) Data toolkit + our subset
. ./data_toolkit/setup.sh
cp "$HERE/ThreadSmith_dataset_module.py" data_toolkit/datasets/ThreadSmith.py
pip install safetensors huggingface_hub

# 4) Hugging Face sign-in (DINOv3 and some weights need you to accept their licence on the website first)
if ! huggingface-cli whoami >/dev/null 2>&1; then
  echo; echo "Sign in to Hugging Face (paste a READ token from https://huggingface.co/settings/tokens):"
  huggingface-cli login
fi
python - <<'P'
import torch, importlib
for m in ["flash_attn", "natten", "o_voxel", "cumesh", "flex_gemm", "nvdiffrast.torch", "utils3d"]:
    try: importlib.import_module(m); print("  ok  ", m)
    except Exception as e: print("  FAIL", m, "-", e)
print("CUDA OK:", torch.cuda.is_available())
P
echo; echo "Setup done. Next: bash run_shirts.sh trial"
