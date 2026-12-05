"""Before / after test: base Pixal3D vs Pixal3D + ThreadSmith LoRA, on the locked test set.

    python compare_test.py --test /workspace/data/ThreadSmith_Shirts_test --loras /workspace/runs/shirts_v1 \
        --out /workspace/runs/shirts_v1_compare [--images extra_pictures_folder] [--strength 1.0]

For every test garment it takes its first condition picture (renders_cond/<sha>/000.png, made by
prepare_data.sh), runs Pixal3D twice with the same seed (LoRA off, LoRA on) and saves both GLBs.
--images adds your own pictures too (for example FLUX ghost-mannequin pictures from ThreadSmith).
Writes compare.html: the picture, base result and LoRA result side by side (open it on your PC
next to the GLBs; it spins the models with Google's <model-viewer>).
"""
from __future__ import annotations

import argparse
import glob
import html
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("PIXAL3D_REPO", HERE.parent / "Pixal3D"))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE))
os.chdir(REPO)

import numpy as np  # noqa: E402
import torch  # noqa: E402
from PIL import Image  # noqa: E402
from safetensors.torch import load_file  # noqa: E402

import inference as inf  # noqa: E402  (Pixal3D's own inference helpers)
import o_voxel  # noqa: E402
import pixal3d_lora as L  # noqa: E402

STAGE_MODEL = {"ss": "sparse_structure_flow_model", "shape512": "shape_slat_flow_model_512",
               "shape1024": "shape_slat_flow_model_1024", "tex1024": "tex_slat_flow_model_1024"}


def to_glb(pipeline, mesh, res, path):
    glb = o_voxel.postprocess.to_glb(
        vertices=mesh.vertices, faces=mesh.faces, attr_volume=mesh.attrs, coords=mesh.coords,
        attr_layout=pipeline.pbr_attr_layout, grid_size=res, aabb=[[-0.5, -0.5, -0.5], [0.5, 0.5, 0.5]],
        decimation_target=300000, texture_size=1024, remesh=True, remesh_band=1, remesh_project=0, use_tqdm=False)
    glb.apply_transform(np.array([[-1, 0, 0, 0], [0, 0, -1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=np.float64))
    glb.export(path, extension_webp=True)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--test", required=True, help="Prepared test set folder (ThreadSmith_<Type>_test)")
    p.add_argument("--loras", required=True, help="Run folder with <stage>/lora_<stage>.safetensors")
    p.add_argument("--out", required=True)
    p.add_argument("--images", default="", help="Extra pictures (png/jpg) to test too")
    p.add_argument("--strength", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--limit", type=int, default=0)
    opt = p.parse_args()
    out = Path(opt.out)
    (out / "base").mkdir(parents=True, exist_ok=True)
    (out / "lora").mkdir(exist_ok=True)
    (out / "input").mkdir(exist_ok=True)

    pics = []
    for d in sorted(glob.glob(os.path.join(opt.test, "renders_cond", "*", "000.png"))):
        pics.append((Path(d).parent.name[:12], d))
    if opt.images:
        for f in sorted(glob.glob(os.path.join(opt.images, "*"))):
            if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                pics.append((Path(f).stem, f))
    if opt.limit:
        pics = pics[:opt.limit]
    names = {}
    meta = os.path.join(opt.test, "metadata.csv")
    if os.path.exists(meta):
        import pandas as pd
        m = pd.read_csv(meta)
        names = {str(s)[:12]: n for s, n in zip(m["sha256"], m.get("name", m["sha256"]))}

    pipeline = inf.init_pipeline(inf.MODEL_PATH)
    loaded = []
    for stage, key in STAGE_MODEL.items():
        f = Path(opt.loras) / stage / f"lora_{stage}.safetensors"
        if f.is_file() and key in pipeline.models:
            n = L.load_lora(pipeline.models[key], {k: v.cuda() for k, v in load_file(str(f)).items()},
                            strength=opt.strength)
            loaded.append(f"{stage} ({n} layers)")
    if not loaded:
        raise SystemExit(f"No lora_<stage>.safetensors found under {opt.loras}")
    print("LoRA loaded:", ", ".join(loaded))
    moge = inf.load_moge_model("cuda")

    rows = []
    for i, (tag, img_path) in enumerate(pics, 1):
        t0 = time.time()
        img = pipeline.preprocess_image(Image.open(img_path))
        inp = out / "input" / f"{tag}.png"
        img.save(inp)
        cam = inf.get_camera_params_wild_moge(str(inp), moge, device="cuda")
        res_files = {}
        for mode in ("base", "lora"):
            for key in STAGE_MODEL.values():
                if key in pipeline.models:
                    L.set_lora_enabled(pipeline.models[key], mode == "lora")
            torch.manual_seed(opt.seed)
            meshes, (_, _, res) = pipeline.run(img, camera_params=cam, seed=opt.seed, preprocess_image=False,
                                               return_latent=True, pipeline_type="1024_cascade")
            f = out / mode / f"{tag}.glb"
            to_glb(pipeline, meshes[0], res, str(f))
            res_files[mode] = f
        rows.append((tag, names.get(tag, Path(img_path).stem)))
        print(f"[{i}/{len(pics)}] {tag}  {time.time() - t0:.0f}s")

    cells = "\n".join(
        f"<tr><td><b>{html.escape(str(n))}</b><br><img src='input/{t}.png'></td>"
        f"<td><model-viewer src='base/{t}.glb' camera-controls auto-rotate></model-viewer></td>"
        f"<td><model-viewer src='lora/{t}.glb' camera-controls auto-rotate></model-viewer></td>"
        f"<td><label><input type=radio name='{t}' value=base> base</label><br>"
        f"<label><input type=radio name='{t}' value=lora> LoRA</label><br>"
        f"<label><input type=radio name='{t}' value=same> same</label></td></tr>" for t, n in rows)
    (out / "compare.html").write_text(f"""<!doctype html><meta charset=utf-8><title>ThreadSmith LoRA test</title>
<script type=module src="https://ajax.googleapis.com/ajax/libs/model-viewer/4.0.0/model-viewer.min.js"></script>
<style>body{{font-family:sans-serif;background:#222;color:#eee}} td{{vertical-align:top;padding:6px}}
img,model-viewer{{width:300px;height:300px;background:#ddd}}</style>
<h2>Base Pixal3D vs + LoRA ({html.escape(', '.join(loaded))}), strength {opt.strength}</h2>
<p>Better = openings open, hollow inside, matches the picture. Pick for each row, then press Count.</p>
<button onclick="let c={{base:0,lora:0,same:0}};document.querySelectorAll('input:checked').forEach(i=>c[i.value]++);alert(JSON.stringify(c))">Count</button>
<table><tr><th>Picture</th><th>Base</th><th>LoRA</th><th>Better?</th></tr>{cells}</table>""", encoding="utf-8")
    json.dump({"loras": loaded, "strength": opt.strength, "n": len(rows)}, open(out / "info.json", "w"))
    print(f"Done: {out / 'compare.html'} (download the whole folder)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
