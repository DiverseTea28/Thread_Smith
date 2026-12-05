"""Re-check the licence and "NoAI" tag of every model still in the dataset, on Sketchfab.

Run it with "Recheck licences.bat" (Training data folder), or:
    python recheck_licences.py "C:\\...\\Training data"

Authors can change a model's licence or add Sketchfab's NoAI tag after we downloaded it.
Your rule: if the licence or AI use isn't clearly OK, leave it out. So this asks Sketchfab
about each model again (slowly, the same polite pace as the collector, with your token)
and writes the answers to _state\\licence_check.jsonl. The review tool reads that file:
- licence changed (not CC0 / CC BY any more), NoAI / CreatedWithAI tag, AI wording,
  age restricted -> auto-rejected, even if you kept it
- no longer on Sketchfab -> stays (its licence was checked when it was downloaded),
  shown as a note
- Sketchfab didn't answer (busy, 429...) -> tried again next time
Models checked OK in the last --days days (default 7) are skipped, so you can stop and
start it again. Rejected models are skipped.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect_clothing as cc  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="Re-check licences / NoAI tags on Sketchfab")
    p.add_argument("root", help="The Training data folder")
    p.add_argument("--checks-per-min", type=float, default=15, help="Sketchfab requests per minute (default 15)")
    p.add_argument("--cooldown-min", type=float, default=15, help="Pause after 'too many requests' (minutes)")
    p.add_argument("--days", type=float, default=7, help="Skip models checked OK this recently (default 7)")
    p.add_argument("--limit", type=int, default=0, help="Only check this many (0 = all)")
    args = p.parse_args()
    root = Path(args.root)
    col = cc.Collector(root, SimpleNamespace(checks_per_min=args.checks_per_min, cooldown_min=args.cooldown_min))
    out_path = root / "_state" / "licence_check.jsonl"
    last: dict[str, dict] = {}
    if out_path.is_file():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                if not rec.get("retry"):
                    last[rec["uid"]] = rec
            except Exception:  # noqa: BLE001
                pass
    decisions = {}
    rp = root / "review.csv"
    if rp.is_file():
        with open(rp, newline="", encoding="utf-8") as f:
            decisions = {r["uid"]: r for r in csv.DictReader(f)}
    todo = []
    for uid, r in col.done.items():
        if r.get("review") == "rejected":
            continue
        d = decisions.get(uid, {})
        if d.get("decision") == "reject" and not d.get("note", "").startswith("auto: licence"):
            continue
        prev = last.get(uid)
        if prev and prev.get("ok") and time.time() - prev.get("when", 0) < args.days * 86400:
            continue
        todo.append(uid)
    if args.limit:
        todo = todo[:args.limit]
    mins = len(todo) / max(args.checks_per_min, 0.1)
    print(f"Licence re-check: {len(todo)} models to ask Sketchfab about (about {mins / 60:.1f} hours at "
          f"{args.checks_per_min:g} per minute). You can stop and start again.", flush=True)
    counts = {"ok": 0, "bad": 0, "gone": 0, "retry": 0}
    t0 = time.time()
    with open(out_path, "a", encoding="utf-8") as out:
        for n, uid in enumerate(todo, 1):
            data, reason = col.live_check(uid)
            rec = {"uid": uid, "when": time.time()}
            if data is not None:
                rec.update(ok=True, licence=cc.norm_licence(data.get("license")))
                counts["ok"] += 1
            elif cc.is_retry_reason(reason):
                rec.update(retry=True, reason=reason)
                counts["retry"] += 1
            elif reason.startswith("no longer on Sketchfab"):
                rec.update(gone=True, reason=reason)
                counts["gone"] += 1
            else:
                rec.update(bad=True, reason=reason)
                counts["bad"] += 1
                print(f"  ! {col.done[uid].get('name', uid)}: {reason}", flush=True)
            out.write(json.dumps(rec) + "\n")
            out.flush()
            if n % 50 == 0 or n == len(todo):
                left = (time.time() - t0) / n * (len(todo) - n)
                print(f"  {n}/{len(todo)} checked: {counts['ok']} OK, {counts['bad']} failed, {counts['gone']} gone, "
                      f"{counts['retry']} to try again (about {left / 60:.0f} min left)", flush=True)
    print("Done. Press 'Re-sort with AI' on the review page (or restart it) to use the results.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
