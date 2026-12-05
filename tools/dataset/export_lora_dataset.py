"""Export one garment type as a Pixal3D training set (for a LoRA).

Run it with "Export LoRA data.bat" (Training data folder), or:
    python export_lora_dataset.py "C:\\...\\Training data" --type Shirts

What it does
1. Picks the models: your Keep choices (and Claude's / auto Keep) of that type that have a
   training copy in _clean\\<Type>\\<Sub-type>\\ (made by Clean models.bat).
   Skips anything the licence re-check failed, and Edit / Reject.
2. Same-shape groups: models that are the same mesh with a different texture (same triangle
   count and size, like the many white cycling jerseys) count as one group. At most
   --max-per-group of each group go into training (default 2), and a group is never split
   between training and test (that would be cheating on the test).
3. Test set (locked): about 10% of each sub-type is held back for testing. The choice is saved
   in _state\\lora_test_set.json and never changes on later runs, so before/after comparisons
   stay fair. New models are added to it by the same rule.
4. Trial set: --trial models (default 30) from the training set, for a cheap first test run.
5. Writes the layout Pixal3D's data toolkit reads, in _export\\<name>\\:
       ThreadSmith_<Type>\\        training set   (raw\\<sha256>.glb, raw\\metadata.csv, metadata.csv)
       ThreadSmith_<Type>_test\\   test set
       ThreadSmith_<Type>_trial\\  trial set
       CREDITS.md / credits.csv   for every model used (CC-BY needs this, ships with the LoRA)
       summary.txt
   and a zip of the whole thing, ready to upload to the rented GPU machine.

Nothing in your dataset is moved or changed. Running it again rebuilds _export\\<name>\\.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review_clothing as rc  # noqa: E402


def sha256_of(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def stable(uid: str) -> str:
    return hashlib.sha1(("threadsmith-test-" + uid).encode()).hexdigest()


def main() -> int:
    p = argparse.ArgumentParser(description="Export a garment type for Pixal3D LoRA training")
    p.add_argument("root", help="The Training data folder")
    p.add_argument("--type", default="Shirts", help="Garment type (folder name), default Shirts")
    p.add_argument("--name", default="", help="Export name (default: the type)")
    p.add_argument("--test", type=float, default=0.10, help="Share held back for testing (default 0.10)")
    p.add_argument("--trial", type=int, default=30, help="Models in the small trial set (default 30)")
    p.add_argument("--max-per-group", type=int, default=2, help="Same-shape models allowed in training (default 2)")
    p.add_argument("--no-zip", action="store_true", help="Don't make the zip")
    opt = p.parse_args()

    root = Path(opt.root)
    typ = opt.type
    if typ not in rc.TYPES:
        raise SystemExit(f"Unknown type {typ!r}. Types: {', '.join(rc.TYPES)}")
    name = opt.name or typ
    ds = rc.Dataset(root, "openai/clip-vit-large-patch14")
    ds.licence()

    # Training copies (latest good 'clean' line per model).
    clean: dict[str, dict] = {}
    for line in (ds.state / "clean_index.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if r.get("mode") == "clean":
            if r.get("ok") and r.get("out"):
                clean[r["uid"]] = r
            else:
                clean.pop(r["uid"], None)

    picked, why_not = [], {}
    for uid, r in ds.records.items():
        d = ds.decisions.get(uid, {})
        if (d.get("type") or r["type"]) != typ:
            continue
        if d.get("decision") != "keep":
            why_not[uid] = "not Keep"
            continue
        if ds.licence_bad(uid):
            why_not[uid] = "licence re-check failed"
            continue
        c = clean.get(uid)
        f = root / c["out"] if c else None
        if not f or not f.is_file():
            why_not[uid] = "no training copy yet (run Clean models.bat)"
            continue
        sub = ds.sub_of(uid, typ)[0]
        dims = c.get("dims") or [0, 0, 0]
        group = f"{c.get('tris')}|" + "|".join(f"{x:.2f}" for x in sorted(dims))
        picked.append({"uid": uid, "file": f, "sub": sub, "group": group, "rec": r, "note": d.get("note", "")})

    if not picked:
        raise SystemExit(f"No {typ} models ready. Reasons: {sorted(set(why_not.values()))}")

    # --- locked test set, chosen per sub-type, by same-shape group ---
    lock_path = ds.state / "lora_test_set.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.is_file() else {}
    locked = set(lock.get(typ, []))
    groups: dict[str, list[dict]] = {}
    for m in picked:
        groups.setdefault(m["group"], []).append(m)
    group_test = {g: any(m["uid"] in locked for m in ms) for g, ms in groups.items()}
    by_sub: dict[str, list[str]] = {}
    for g, ms in groups.items():
        by_sub.setdefault(ms[0]["sub"], []).append(g)
    for sub, gs in by_sub.items():
        want = math.ceil(len(gs) * opt.test) if len(gs) >= 5 else 0
        have = sum(group_test[g] for g in gs)
        for g in sorted((g for g in gs if not group_test[g]), key=lambda g: stable(groups[g][0]["uid"])):
            if have >= want:
                break
            group_test[g] = True
            have += 1
    test, train, dropped = [], [], []
    for g, ms in groups.items():
        ms.sort(key=lambda m: stable(m["uid"]))
        if group_test[g]:
            test.extend(ms[:1])  # one per group is enough to test with
        else:
            train.extend(ms[:opt.max_per_group])
            dropped.extend(ms[opt.max_per_group:])
    lock[typ] = sorted(locked | {m["uid"] for m in test})
    lock_path.write_text(json.dumps(lock, indent=1), encoding="utf-8")
    train.sort(key=lambda m: stable(m["uid"]))
    trial = sorted(train, key=lambda m: stable("trial" + m["uid"]))[:opt.trial]

    # --- write the export ---
    out = root / "_export" / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    def write_set(folder: str, models: list[dict]) -> None:
        base = out / folder
        (base / "raw").mkdir(parents=True)
        rows = []
        for m in models:
            sha = sha256_of(m["file"])
            shutil.copy2(m["file"], base / "raw" / f"{sha}.glb")
            rows.append({"sha256": sha, "file_identifier": m["uid"], "local_path": f"raw/{sha}.glb",
                         "type": typ, "sub_type": m["sub"], "name": m["rec"].get("name", "")})
        with open(base / "metadata.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        with open(base / "raw" / "metadata.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["sha256", "local_path"])
            w.writeheader()
            w.writerows({"sha256": r["sha256"], "local_path": r["local_path"]} for r in rows)

    write_set(f"ThreadSmith_{name}", train)
    write_set(f"ThreadSmith_{name}_test", test)
    write_set(f"ThreadSmith_{name}_trial", trial)

    used = train + test
    with open(out / "credits.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["set", "type", "sub_type", "title", "author", "licence", "link", "changed"])
        for s, ms in (("train", train), ("test", test)):
            for m in ms:
                r = m["rec"]
                w.writerow([s, typ, m["sub"], r.get("name", ""), r.get("author", ""), r.get("licence", ""),
                            r.get("url", ""), "yes" if r.get("edited") else ""])
    lines = [f"# ThreadSmith {name} LoRA: credits", "",
             "3D models used to train this LoRA. Licences: CC0 and CC BY (https://creativecommons.org/licenses/by/4.0/).",
             "Models were cleaned up for training (merged into one mesh, centred, scaled; extra parts removed where noted).", ""]
    for m in sorted(used, key=lambda m: m["rec"].get("name", "").lower()):
        r = m["rec"]
        lines.append(f"- \"{r.get('name', '')}\" by {r.get('author', '?')}, {r.get('licence', '')}, {r.get('url', '')}"
                     + (" (changed)" if r.get("edited") else ""))
    (out / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def counts(ms):
        c: dict[str, int] = {}
        for m in ms:
            c[m["sub"]] = c.get(m["sub"], 0) + 1
        return ", ".join(f"{k} {v}" for k, v in sorted(c.items(), key=lambda kv: -kv[1]))
    reasons: dict[str, int] = {}
    for v in why_not.values():
        reasons[v] = reasons.get(v, 0) + 1
    lic = ds.licence()
    unchecked = sum(1 for m in used if m["uid"] not in lic)
    summary = [
        f"ThreadSmith LoRA export: {name}   ({time.strftime('%Y-%m-%d %H:%M')})",
        (f"WARNING: {unchecked} of these models haven't had the licence re-check yet. "
         "Let Recheck licences.bat finish, then export again before the real training run."
         if unchecked else "Licence re-check: all models checked OK."),
        f"Training: {len(train)}   ({counts(train)})",
        f"Test (locked): {len(test)}   ({counts(test)})",
        f"Trial: {len(trial)}",
        f"Left out as extra same-shape copies: {len(dropped)}",
        f"Same-shape groups: {len(groups)} ({sum(1 for ms in groups.values() if len(ms) > 1)} with more than one model)",
        "Not used: " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items(), key=lambda kv: -kv[1])),
    ]
    (out / "summary.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print("\n".join(summary))

    if not opt.no_zip:
        zp = root / "_export" / f"ThreadSmith_{name}_lora_data.zip"
        zp.unlink(missing_ok=True)
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:  # GLBs are already compressed
            for f in sorted(out.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(out))
        print(f"Zip for the GPU machine: {zp} ({zp.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
