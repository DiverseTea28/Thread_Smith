"""Blender jobs for the clothing dataset (runs Blender in the background, no windows).

Run it with "Clean models.bat" (Training data folder), or:
    python clean_models.py "C:\\...\\Training data" [--what pics,edit,clean]

Three jobs, in this order (each model is only done once; changed files are done again):
1. pics  - new pictures for models whose picture came out blank or couldn't be made in the
           browser. The review tool's AI then checks them.
2. edit  - for models marked Edit: finds the mannequin / body / character and deletes it
           (by part names like "body", "skin", "mannequin", or else the big solid part in
           the middle). Saves a cleaned copy + picture in _state\\cleaned_edit. Nothing is
           replaced: on the review page each Edit card shows the cleaned picture and a
           "Use cleaned version" button (the original is kept in _state\\originals).
3. clean - for kept models: makes the training copy in _clean\\<Type>\\<Sub-type>\\:
           one mesh, centred, scaled to 1 unit, meshes over --max-tris cut down, textures
           over --max-tex shrunk. Your original files are never changed.
Results go to _state\\clean_index.jsonl (the review page and its Report read it).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import review_clothing as rc  # noqa: E402


def find_blender(given: str) -> str:
    if given:
        return given
    found = sorted(glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"))
    if found:
        return found[-1]
    w = shutil.which("blender")
    if w:
        return w
    raise SystemExit("Couldn't find Blender. Pass --blender \"C:\\path\\to\\blender.exe\".")


def compose(base: str, dest: Path) -> bool:
    """4 Blender pictures (base_0..3.png) -> one 2x2 JPEG like the review page's."""
    from PIL import Image
    tiles = []
    for k in range(4):
        f = Path(f"{base}_{k}.png")
        if not f.is_file():
            return False
        tiles.append(Image.open(f).convert("RGB").resize((320, 320)))
    sheet = Image.new("RGB", (640, 640), (233, 233, 233))
    for k, t in enumerate(tiles):
        sheet.paste(t, ((k % 2) * 320, (k // 2) * 320))
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    sheet.save(tmp, "JPEG", quality=88)
    os.replace(tmp, dest)
    for k in range(4):
        Path(f"{base}_{k}.png").unlink(missing_ok=True)
    return True


class Runner:
    def __init__(self, ds: rc.Dataset, opt):
        self.ds, self.opt = ds, opt
        self.blender = find_blender(opt.blender)
        self.tmp = ds.state / "clean_tmp"
        self.tmp.mkdir(exist_ok=True)
        self.log = open(ds.state / "clean_log.txt", "a", encoding="utf-8")
        self.index = open(ds.state / "clean_index.jsonl", "a", encoding="utf-8")

    def say(self, text: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {text}"
        print(line, flush=True)
        self.log.write(line + "\n")
        self.log.flush()

    def run_blender(self, jobs: list[dict]) -> dict[str, dict]:
        spec = self.tmp / f"jobs_{os.getpid()}.json"
        res = Path(str(spec) + ".results.jsonl")
        res.unlink(missing_ok=True)
        spec.write_text(json.dumps({"jobs": jobs, "max_tris": self.opt.max_tris, "max_tex": self.opt.max_tex}),
                        encoding="utf-8")
        cmd = [self.blender, "-b", "--factory-startup", "--python", str(HERE / "blender_clean_worker.py"), "--",
               str(spec)]
        try:
            subprocess.run(cmd, stdout=self.log, stderr=subprocess.STDOUT, timeout=self.opt.timeout * len(jobs),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            self.say(f"  Blender took too long on this batch of {len(jobs)}")
        out = {}
        if res.is_file():
            for line in res.read_text(encoding="utf-8").splitlines():
                try:
                    r = json.loads(line)
                    out[r["uid"]] = r
                except Exception:  # noqa: BLE001
                    pass
        return out

    def finish(self, job: dict, r: dict) -> None:
        """Turn Blender's pictures into a JPEG and write the index line."""
        ds, uid = self.ds, job["uid"]
        if r.get("ok"):
            if job["mode"] == "pics":
                dest = ds.thumb_path(uid)
            else:
                dest = Path(job["pics"] + ".jpg")
            if not compose(job["pics"], dest):
                r["ok"] = False
                r["error"] = "Blender made no pictures"
        rec = {k: v for k, v in r.items() if k != "trace"}
        rec.update(uid=uid, mode=job["mode"], src_bytes=job["src_bytes"], when=time.time(),
                   out=os.path.relpath(job["out"], ds.root) if job["mode"] != "pics" else "",
                   pic=os.path.relpath(job["pics"] + ".jpg", ds.root) if job["mode"] != "pics" else "")
        self.index.write(json.dumps(rec) + "\n")
        self.index.flush()

    def do(self, jobs: list[dict], label: str) -> None:
        if not jobs:
            self.say(f"{label}: nothing to do.")
            return
        self.say(f"{label}: {len(jobs)} models.")
        t0, done, ok = time.time(), 0, 0
        b = max(1, self.opt.batch)
        for i in range(0, len(jobs), b):
            batch = jobs[i:i + b]
            got = self.run_blender(batch)
            missing = [j for j in batch if j["uid"] not in got]
            if missing and len(batch) > 1:  # Blender crashed part way: do the rest one at a time
                for j in missing:
                    got.update(self.run_blender([j]))
            for j in batch:
                r = got.get(j["uid"], {"ok": False, "error": "Blender stopped (crashed or too slow on this model)"})
                self.finish(j, r)
                ok += bool(r.get("ok"))
                done += 1
            el = time.time() - t0
            self.say(f"  {label}: {done}/{len(jobs)} done, {ok} OK (about {el / done * (len(jobs) - done) / 60:.0f} "
                     f"min left)")


def main() -> int:
    p = argparse.ArgumentParser(description="Blender jobs for the clothing dataset")
    p.add_argument("root", help="The Training data folder")
    p.add_argument("--what", default="pics,edit,clean", help="Which jobs: pics,edit,clean (default all three)")
    p.add_argument("--blender", default="", help="Path to blender.exe (default: newest in Program Files)")
    p.add_argument("--batch", type=int, default=12, help="Models per Blender start (default 12)")
    p.add_argument("--timeout", type=float, default=120, help="Seconds allowed per model (default 120)")
    p.add_argument("--max-tris", type=int, default=200_000, help="Cut meshes down to this many triangles")
    p.add_argument("--max-tex", type=int, default=2048, help="Shrink textures bigger than this (pixels)")
    p.add_argument("--limit", type=int, default=0, help="Only this many models per job (for testing)")
    p.add_argument("--redo", action="store_true", help="Do models again even if already done")
    p.add_argument("--uids", default="", help="Only these model ids (comma list, for testing)")
    opt = p.parse_args()
    ds = rc.Dataset(Path(opt.root), "openai/clip-vit-large-patch14")
    ds.scan_blank(quiet=True)
    want = {w.strip() for w in opt.what.split(",")}
    only = {u.strip() for u in opt.uids.split(",") if u.strip()}
    idx = {} if opt.redo else ds.cleaned()
    run = Runner(ds, opt)
    jobs = {"pics": [], "edit": [], "clean": []}
    for uid, r in ds.records.items():
        if only and uid not in only:
            continue
        src = ds.path_of(r)
        if not src.is_file():
            continue
        size = src.stat().st_size
        d = ds.decisions.get(uid, {})
        typ = d.get("type") or r["type"]
        base = dict(uid=uid, src=str(src.resolve()), src_bytes=size)
        name = safe = rc.safe_name(uid)
        if "pics" in want and d.get("decision") != "reject" and (ds.is_blank(uid) or not ds.has_thumb(uid)):
            prev = idx.get((uid, "pics"))
            if not (prev and prev.get("src_bytes") == size):
                jobs["pics"].append({**base, "mode": "pics", "out": "", "pics": str(run.tmp / f"p_{safe}")})
        if "edit" in want and d.get("decision") == "edit":
            prev = idx.get((uid, "strip"))
            if not (prev and prev.get("src_bytes") == size):
                folder = ds.state / "cleaned_edit"
                folder.mkdir(exist_ok=True)
                jobs["edit"].append({**base, "mode": "strip", "out": str(folder / f"{name}.glb"),
                                     "pics": str(folder / name)})
        if "clean" in want and d.get("decision") == "keep":
            sub = ds.sub_of(uid, typ)[0]
            out = ds.root / "_clean" / typ / sub / src.name
            prev = idx.get((uid, "clean"))
            if prev and prev.get("src_bytes") == size:
                old = ds.root / prev.get("out", "")
                if prev.get("ok") and prev.get("out") and old != out and old.is_file():
                    out.parent.mkdir(parents=True, exist_ok=True)  # type or sub-type changed: just move it
                    shutil.move(str(old), str(out))
                    prev = dict(prev, out=os.path.relpath(out, ds.root), when=time.time())
                    run.index.write(json.dumps(prev) + "\n")
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            jobs["clean"].append({**base, "mode": "clean", "out": str(out),
                                  "pics": str(ds.root / "_clean" / "_previews" / name)})
    (ds.root / "_clean" / "_previews").mkdir(parents=True, exist_ok=True)
    for k in jobs:
        if opt.limit:
            jobs[k] = jobs[k][:opt.limit]
    run.say(f"Blender: {run.blender}")
    run.do(jobs["pics"], "New pictures")
    run.do(jobs["edit"], "Edit pile (remove body)")
    run.do(jobs["clean"], "Training copies")
    run.say("All done. The review page picks up the results by itself (or press Re-sort with AI).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
