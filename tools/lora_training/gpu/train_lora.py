"""Train a ThreadSmith LoRA for one Pixal3D stage. Runs on the rented Linux GPU machine.

Put this folder next to (or inside) the Pixal3D repo and run, for example:
    python train_lora.py --stage shape512 --data ThreadSmith_Shirts=/workspace/data/ThreadSmith_Shirts \
        --out /workspace/runs/shirts_shape512 --steps 2000

Stages (they match the four Pixal3D models in its pipeline.json):
    ss        rough shape, 64^3 sparse structure      (config ss_..._ft64)
    shape512  shape at 512                            (config slat_flow_img2shape_..._ft512)
    shape1024 shape at 1024 (fine detail)             (config slat_flow_img2shape_..._ft1024)
    tex1024   texture at 1024                         (config slat_flow_imgshape2tex_..._ft1024)

What it does differently from Pixal3D's own train.py:
- loads the released Pixal3D weights for that stage from Hugging Face (TencentARC/Pixal3D),
- adds LoRA layers and freezes everything else (only the LoRA trains),
- saves only the LoRA (a few tens of MB), and at the end writes
  <out>/lora_<stage>.safetensors (EMA weights) ready for ThreadSmith.
It reuses Pixal3D's dataset, trainer, sampling and logging as they are.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("PIXAL3D_REPO", HERE.parent / "Pixal3D"))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))

import torch  # noqa: E402
from easydict import EasyDict as edict  # noqa: E402

import pixal3d_lora as L  # noqa: E402

STAGES = {
    # stage: (training config, words that pick the released model in pipeline.json, data keys)
    "ss": ("ss_flow_img_dit_1_3B_32_bf16_proj_finetune_ft64.json", ["ss_flow", "64"],
           {"ss_latent": "ss_latents/ss_enc_conv3d_16l8_fp16_64_view"}),
    "shape512": ("slat_flow_img2shape_dit_1_3B_256_bf16_proj_finetune_ft512.json", ["img2shape", "512"],
                 {"shape_latent": "shape_latents/shape_enc_next_dc_f16c32_fp16_512_view"}),
    "shape1024": ("slat_flow_img2shape_dit_1_3B_512_bf16_proj_finetune_ft1024.json", ["img2shape", "1024"],
                  {"shape_latent": "shape_latents/shape_enc_next_dc_f16c32_fp16_1024_view"}),
    "tex1024": ("slat_flow_imgshape2tex_dit_1_3B_512_bf16_proj_finetune_ft1024.json", ["imgshape2tex", "1024"],
                {"shape_latent": "shape_latents/shape_enc_next_dc_f16c32_fp16_1024_view",
                 "pbr_latent": "pbr_latents/tex_enc_next_dc_f16c32_fp16_1024_view"}),
}


def find_base_weights(stage: str, repo_id: str) -> str:
    """Download the released flow model for this stage; returns the path without extension."""
    from huggingface_hub import hf_hub_download
    pj = json.load(open(hf_hub_download(repo_id, "pipeline.json")))
    names = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and "flow" in x:
            names.append(x)
    walk(pj)
    words = STAGES[stage][1]
    hits = [n for n in names if all(w in n for w in words) and "_mv" not in n]
    if len(hits) != 1:
        raise SystemExit(f"Couldn't pick the {stage} model from pipeline.json (found {hits} among {names}). "
                         f"Pass --base ckpts/<name>.")
    return hits[0]


def load_base(model: torch.nn.Module, base: str, repo_id: str) -> None:
    from huggingface_hub import hf_hub_download
    from safetensors.torch import load_file
    if os.path.exists(base + ".safetensors"):
        f = base + ".safetensors"
    else:
        f = hf_hub_download(repo_id, base + ".safetensors")
    ck = load_file(f)
    sd = model.state_dict()
    out, remapped, padded = {}, 0, 0
    for k, v in ck.items():
        key = k
        if key not in sd and ".cross_attn." in key:
            a, b = key.split(".cross_attn.", 1)
            alt = f"{a}.cross_attn.cross_attn_block.{b}"
            if alt in sd:
                key, remapped = alt, remapped + 1
        if key not in sd:
            continue
        if v.shape != sd[key].shape:
            if "proj_linear.weight" in key and v.dim() == 2 and v.shape[0] == sd[key].shape[0]:
                w = torch.zeros_like(sd[key])
                w[:, :v.shape[1]] = v
                v, padded = w, padded + 1
            else:
                raise SystemExit(f"Shape mismatch for {key}: {tuple(v.shape)} vs {tuple(sd[key].shape)}. "
                                 f"Wrong config for this stage?")
        out[key] = v.to(sd[key].dtype)
    missing = [k for k in sd if k not in out and not k.endswith("rope_phases")]
    if missing:
        raise SystemExit(f"Base weights are missing {len(missing)} keys, e.g. {missing[:5]}")
    model.load_state_dict(out, strict=False)
    print(f"Loaded base weights {base} ({len(out)} tensors, {remapped} renamed, {padded} padded).")


def main() -> int:
    p = argparse.ArgumentParser(description="Train a Pixal3D LoRA (ThreadSmith)")
    p.add_argument("--stage", required=True, choices=list(STAGES))
    p.add_argument("--data", action="append", required=True,
                   help="NAME=FOLDER of a prepared dataset (repeat for more)")
    p.add_argument("--out", required=True, help="Output folder")
    p.add_argument("--steps", type=int, default=2000)
    p.add_argument("--rank", type=int, default=32)
    p.add_argument("--alpha", type=float, default=None, help="Default: same as rank")
    p.add_argument("--lr", type=float, default=1e-4)
    p.add_argument("--batch", type=int, default=0, help="Batch per GPU (default: the config's)")
    p.add_argument("--ema", type=float, default=0.99, help="EMA rate for the LoRA (0.99 suits short runs)")
    p.add_argument("--save-every", type=int, default=500)
    p.add_argument("--sample-every", type=int, default=500)
    p.add_argument("--base", default="", help="Released model path in the HF repo, e.g. ckpts/<name> (auto)")
    p.add_argument("--repo-id", default="TencentARC/Pixal3D")
    p.add_argument("--tryrun", action="store_true", help="Build everything, don't train")
    opt = p.parse_args()

    from pixal3d import datasets, models, trainers

    cfg_name, _, keys = STAGES[opt.stage]
    cfg = edict(json.load(open(REPO / "configs" / "gen" / cfg_name)))
    data_dir = {}
    for item in opt.data:
        name, folder = item.split("=", 1)
        d = {"base": folder, "render_cond": f"{folder}/renders_cond"}
        d.update({k: f"{folder}/{v}" for k, v in keys.items()})
        data_dir[name] = d
    os.makedirs(opt.out, exist_ok=True)

    targs = cfg.trainer.args
    targs.max_steps = opt.steps
    targs.optimizer.args.lr = opt.lr
    targs.optimizer.args.weight_decay = 0.0
    targs.ema_rate = [opt.ema]
    targs.i_save = opt.save_every
    targs.i_sample = opt.sample_every
    targs.i_print = 50
    targs.pop("finetune_ckpt", None)  # we load the base weights ourselves (below)
    if opt.batch:
        targs.batch_size_per_gpu = opt.batch
        targs.batch_split = min(targs.get("batch_split", 1), opt.batch)
    info = {"stage": opt.stage, "config": cfg_name, "rank": opt.rank, "alpha": opt.alpha or opt.rank,
            "lr": opt.lr, "steps": opt.steps, "data": data_dir, "targets": L.DEFAULT_TARGETS}

    torch.manual_seed(0)
    dataset = getattr(datasets, cfg.dataset.name)(json.dumps(data_dir), **dict(cfg.dataset.args))
    print(f"Dataset: {len(dataset)} samples")
    if len(dataset) == 0:
        raise SystemExit("The dataset is empty: did prepare_data.sh finish for this stage?")

    model_dict = {n: getattr(models, m.name)(**m.args).cuda() for n, m in cfg.models.items()}
    base = opt.base or find_base_weights(opt.stage, opt.repo_id)
    info["base"] = f"{opt.repo_id}/{base}"
    load_base(model_dict["denoiser"], base, opt.repo_id)
    layers = L.add_lora(model_dict["denoiser"], rank=opt.rank, alpha=opt.alpha)
    tr, tot = L.freeze_all_but_lora(model_dict["denoiser"])
    print(f"LoRA on {len(layers)} layers: {tr / 1e6:.1f}M trainable of {tot / 1e6:.0f}M")
    info["layers"] = len(layers)
    json.dump(info, open(os.path.join(opt.out, "lora_info.json"), "w"), indent=2)

    tcls = getattr(trainers, cfg.trainer.name)
    orig = tcls._master_params_to_state_dicts

    def lora_only(self, master_params):  # checkpoints hold only the LoRA
        return {n: L.lora_state_dict(sd) for n, sd in orig(self, master_params).items()}
    tcls._master_params_to_state_dicts = lora_only

    trainer = tcls(model_dict, dataset, **targs, output_dir=opt.out, load_dir=None, step=None)
    if opt.tryrun:
        print("Try run OK.")
        return 0
    trainer.run()

    # Export the EMA LoRA (and the raw one) as safetensors for ThreadSmith.
    from safetensors.torch import save_file
    ck = sorted(glob.glob(os.path.join(opt.out, "ckpts", f"denoiser_ema{opt.ema}_step*.pt")))
    raw = sorted(glob.glob(os.path.join(opt.out, "ckpts", "denoiser_step*.pt")))
    meta = {k: str(v) for k, v in info.items() if k != "data"}
    for src, name in ((ck[-1] if ck else None, f"lora_{opt.stage}.safetensors"),
                      (raw[-1] if raw else None, f"lora_{opt.stage}_raw.safetensors")):
        if src:
            sd = {k: v.float().contiguous() for k, v in torch.load(src, map_location="cpu").items()}
            save_file(sd, os.path.join(opt.out, name), metadata=meta)
            print(f"Saved {name} ({sum(v.numel() for v in sd.values()) / 1e6:.1f}M numbers)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
