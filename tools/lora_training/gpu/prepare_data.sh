#!/usr/bin/env bash
# Turn an exported ThreadSmith set into Pixal3D training data (renders, voxels, latents).
# Usage:  bash prepare_data.sh /workspace/data/ThreadSmith_Shirts [shape|all]
#   shape (default): what the shape LoRAs need (ss, shape512, shape1024)
#   all:             also the texture data (tex1024)
set -euo pipefail
ROOT="$1"; WHAT="${2:-shape}"
cd "${PIXAL3D_REPO:-/workspace/Pixal3D}"
T=data_toolkit
meta() { python $T/build_metadata.py ThreadSmith --root "$ROOT" >/dev/null; }
step() { echo; echo "=== $1  ($(date +%H:%M:%S)) ==="; }

meta
step "1/7 Picture renders (Blender, 2 views per model)"; python $T/render_cond.py ThreadSmith --root "$ROOT" --num_cond_views 2; meta
step "2/7 Mesh dump";                                    python $T/dump_mesh.py ThreadSmith --root "$ROOT"; meta
if [ "$WHAT" = "all" ]; then step "2b PBR dump"; python $T/dump_pbr.py ThreadSmith --root "$ROOT"; meta; fi
python $T/asset_stats.py --root "$ROOT"; meta
step "3/7 View-aligned voxels 512,1024";                 python $T/dual_grid_view.py ThreadSmith --root "$ROOT" --resolution 512,1024 --view_indices 0-1; meta
if [ "$WHAT" = "all" ]; then step "3b PBR voxels"; python $T/voxelize_pbr_view.py ThreadSmith --root "$ROOT" --resolution 1024 --view_indices 0-1; meta; fi
step "4/7 Shape latents 512";                            python $T/encode_shape_latent_view.py --root "$ROOT" --resolution 512 --view_indices 0-1; meta
step "5/7 Shape latents 1024";                           python $T/encode_shape_latent_view.py --root "$ROOT" --resolution 1024 --view_indices 0-1; meta
step "6/7 Rough-shape latents 64";                       python $T/encode_ss_latent_view.py --root "$ROOT" --shape_latent_name shape_enc_next_dc_f16c32_fp16_1024 --resolution 64 --view_indices 0-1; meta
if [ "$WHAT" = "all" ]; then step "6b Texture latents"; python $T/encode_pbr_latent_view.py --root "$ROOT" --resolution 1024 --view_indices 0-1; meta; fi
step "7/7 Check"
cat "$ROOT/statistics.txt"
for d in renders_cond shape_latents/shape_enc_next_dc_f16c32_fp16_512_view shape_latents/shape_enc_next_dc_f16c32_fp16_1024_view ss_latents/ss_enc_conv3d_16l8_fp16_64_view; do
  n=$(find "$ROOT/$d" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l); echo "  $d: $n models"
done
echo "Done: $ROOT"
