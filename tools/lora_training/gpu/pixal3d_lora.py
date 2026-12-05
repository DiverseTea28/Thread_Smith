"""Small LoRA add-on for Pixal3D's flow models (training and loading).

A LoRA adds two small matrices (A and B) next to a big Linear layer:
    y = W x + b + (alpha / rank) * B (A x)
W stays frozen; only A and B are trained. B starts at zero, so a fresh LoRA changes nothing.

The LoRA tensors are added to the existing layers, so the model's own weight names stay the
same (the base checkpoint still loads), and the LoRA file only holds keys ending in
".lora_A" / ".lora_B".

Used by train_lora.py (training) and later by ThreadSmith's engine (loading on top of Pixal3D).
"""
from __future__ import annotations

import math
import re

import torch
import torch.nn as nn
import torch.nn.functional as F

# Attention in/out layers, the feed-forward layers and the per-block picture projection.
# (The adaLN "modulation" layers are left alone.)
DEFAULT_TARGETS = r"(to_qkv|to_q|to_kv|to_out|mlp\.mlp\.0|mlp\.mlp\.2|proj_linear)$"


def _lora_delta(self, x: torch.Tensor) -> torch.Tensor:
    h = F.linear(self.lora_drop(x), self.lora_A.to(x.dtype))
    return F.linear(h, self.lora_B.to(x.dtype)) * self.lora_scale


def _lora_linear(self, x: torch.Tensor) -> torch.Tensor:
    y = F.linear(x, self.weight, self.bias)
    if self.lora_enabled:
        y = y + _lora_delta(self, x)
    return y


_CLASSES: dict[type, type] = {}


def _lora_class(cls: type) -> type:
    """A subclass of the layer's own class whose forward adds the LoRA."""
    if cls in _CLASSES:
        return _CLASSES[cls]
    if cls.__name__ == "SparseLinear":
        def forward(self, input):  # input is a VarLenTensor / SparseTensor
            return input.replace(_lora_linear(self, input.feats))
    else:
        def forward(self, x):
            return _lora_linear(self, x)
    new = type(f"LoRA{cls.__name__}", (cls,), {"forward": forward})
    _CLASSES[cls] = new
    return new


def add_lora(model: nn.Module, rank: int = 32, alpha: float | None = None, dropout: float = 0.0,
             targets: str = DEFAULT_TARGETS) -> list[str]:
    """Add LoRA to every nn.Linear whose name matches `targets`. Returns the layer names."""
    alpha = float(alpha if alpha is not None else rank)
    pat = re.compile(targets)
    done = []
    for name, mod in list(model.named_modules()):
        if not isinstance(mod, nn.Linear) or not pat.search(name) or hasattr(mod, "lora_A"):
            continue
        dev, dt = mod.weight.device, torch.float32
        mod.lora_A = nn.Parameter(torch.empty(rank, mod.in_features, device=dev, dtype=dt))
        mod.lora_B = nn.Parameter(torch.zeros(mod.out_features, rank, device=dev, dtype=dt))
        nn.init.kaiming_uniform_(mod.lora_A, a=math.sqrt(5))
        mod.lora_scale = alpha / rank
        mod.lora_drop = nn.Dropout(dropout) if dropout > 0 else nn.Identity()
        mod.lora_enabled = True
        mod.__class__ = _lora_class(type(mod))
        done.append(name)
    return done


def freeze_all_but_lora(model: nn.Module) -> tuple[int, int]:
    """Only the LoRA numbers train. Returns (trainable, total) parameter counts."""
    tr = tot = 0
    for n, p in model.named_parameters():
        p.requires_grad = ".lora_" in n
        tot += p.numel()
        tr += p.numel() if p.requires_grad else 0
    return tr, tot


def lora_state_dict(sd: dict) -> dict:
    return {k: v for k, v in sd.items() if ".lora_" in k}


def set_lora_enabled(model: nn.Module, on: bool) -> None:
    for m in model.modules():
        if hasattr(m, "lora_enabled"):
            m.lora_enabled = on


def load_lora(model: nn.Module, lora: dict, strength: float = 1.0, alpha: float | None = None) -> int:
    """Add LoRA layers matching the file's keys and load them. strength 0..1+ scales the effect."""
    names = sorted({k.rsplit(".lora_", 1)[0] for k in lora})
    rank = next(v for k, v in lora.items() if k.endswith("lora_A")).shape[0]
    add_lora(model, rank=rank, alpha=alpha, targets="^(" + "|".join(re.escape(n) for n in names) + ")$")
    missing = model.load_state_dict(lora, strict=False)
    if missing.unexpected_keys:
        raise RuntimeError(f"LoRA keys not in model: {missing.unexpected_keys[:5]}")
    for m in model.modules():
        if hasattr(m, "lora_scale"):
            m.lora_scale *= strength
    return len(names)


def merge_lora(model: nn.Module) -> int:
    """Bake the LoRA into the weights (faster inference, can't be switched off after)."""
    n = 0
    for m in model.modules():
        if hasattr(m, "lora_A") and m.lora_enabled:
            with torch.no_grad():
                m.weight += (m.lora_B.float() @ m.lora_A.float() * m.lora_scale).to(m.weight.dtype)
            m.lora_enabled = False
            n += 1
    return n
