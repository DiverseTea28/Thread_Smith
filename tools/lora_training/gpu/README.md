# ThreadSmith LoRA training (rented GPU)

These files go on the rented Linux GPU machine. Your PC does the collecting, review and export
(`Export LoRA data.bat`); this folder does the heavy part.

| File | What it does |
|---|---|
| `setup_gpu_machine.sh` | One-time setup: TRELLIS.2 + Pixal3D + data toolkit, Hugging Face sign-in, import check |
| `prepare_data.sh` | Turns an exported set into training data: picture renders, voxels, latents |
| `train_lora.py` | Trains a LoRA for one Pixal3D stage (`ss`, `shape512`, `shape1024`, `tex1024`) |
| `pixal3d_lora.py` | The LoRA itself (also what ThreadSmith's engine will use to load it) |
| `run_shirts.sh` | Everything in order: `trial`, `full`, `test` |
| `compare_test.py` | Base vs LoRA on the locked test set, makes `compare.html` |
| `ThreadSmith_dataset_module.py` | Lets Pixal3D's data toolkit read our exports (copied in by setup) |

## Steps

1. **Before renting:** let `Recheck licences.bat` finish on your PC, then run `Export LoRA data.bat`
   again. Check `_export\Shirts\summary.txt` says "all models checked OK".
2. **Rent a machine:** RunPod or Vast.ai, 1x A100 80GB or H100 (L40S 48GB may work for the trial),
   template "PyTorch 2.6 / CUDA 12.4", disk 150 GB+. Add a network volume if you want to keep the
   prepared data for later runs.
3. **Upload:** this `gpu` folder to `/workspace/threadsmith_lora/`, and
   `ThreadSmith_Shirts_lora_data.zip` to `/workspace/data/`.
4. **Hugging Face:** make a free account, accept the licence on the DINOv3 model page
   (facebook/dinov3-vitl16-pretrain-lvd1689m) and make a READ token. Setup asks for it.
5. Run, in the machine's terminal:
   ```
   cd /workspace/threadsmith_lora
   bash setup_gpu_machine.sh        # once, ~20-40 min
   bash run_shirts.sh trial         # 30 shirts, 200 steps per stage: finds problems cheaply
   bash run_shirts.sh full          # the real Shirts LoRA (~291 shirts, 2000 steps per stage)
   bash run_shirts.sh test          # before/after on the 34 locked test shirts
   ```
6. **Download** `/workspace/runs/shirts_v1/download/` (the LoRA files) and
   `/workspace/runs/shirts_v1_compare/` (open `compare.html`). Then **stop the machine**.

## Notes
- The trial run is there to catch install or data problems for a few dollars. If anything fails,
  copy the last 50 lines of output to Claude.
- The first LoRA is shape only (ss + shape512 + shape1024): that's where open sleeves and hollow
  garments come from. Texture (`tex1024`) can come later: `prepare_data.sh <set> all`, then
  `train_lora.py --stage tex1024`.
- Settings to change if results are weak: `STEPS=4000 bash run_shirts.sh full`, or `--rank 64`, or
  `--lr 5e-5` if results get worse than base.
