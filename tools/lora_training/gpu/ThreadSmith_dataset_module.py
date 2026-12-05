"""Pixal3D data_toolkit subset for ThreadSmith exports.
setup_gpu_machine.sh copies this to Pixal3D/data_toolkit/datasets/ThreadSmith.py, so the toolkit
commands work with the subset name "ThreadSmith", e.g.
    python data_toolkit/render_cond.py ThreadSmith --root /workspace/data/ThreadSmith_Shirts
The export (export_lora_dataset.py) already puts every GLB in raw/<sha256>.glb and writes
metadata.csv (with local_path), so there is nothing to download.
"""
import os
import pandas as pd

from .ABO import foreach_instance, _process_instance  # noqa: F401  (same per-model loop)


def add_args(parser):
    pass


def get_metadata(root=None, **kwargs):
    return pd.read_csv(os.path.join(root, "raw", "metadata.csv"))


def download(metadata, root, **kwargs):
    return pd.read_csv(os.path.join(root, "raw", "metadata.csv"))
