"""One-off: write Claude's Shirts review (claude_shirt_changes.json) into review.csv.
Backs up review.csv first. Notes start with 'claude:' so you can find and undo them on the page."""
import csv, json, os, shutil, sys, time
from pathlib import Path
root = Path(sys.argv[1]); here = Path(__file__).resolve().parent
changes = json.load(open(here / "claude_shirt_changes.json", encoding="utf-8"))
recs = {}
for line in (root / "_state" / "done.jsonl").read_text(encoding="utf-8").splitlines():
    r = json.loads(line); recs[r["uid"]] = r
rp = root / "review.csv"
shutil.copy2(rp, root / "_state" / "review_before_claude_2026-11-25.csv")
with open(rp, newline="", encoding="utf-8") as f:
    rows = {r["uid"]: r for r in csv.DictReader(f)}
n = 0
for c in changes:
    r = recs[c["uid"]]
    old = rows.get(c["uid"], {})
    rows[c["uid"]] = {"uid": c["uid"], "decision": c["decision"], "type": c["type"], "sub": old.get("sub", ""),
                      "note": c["note"], "name": r.get("name", ""), "file": r["file"],
                      "when": time.strftime("%Y-%m-%d %H:%M")}
    n += 1
tmp = root / "review.csv.tmp"
with open(tmp, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=["uid", "decision", "type", "sub", "note", "name", "file", "when"])
    w.writeheader()
    for row in rows.values():
        w.writerow({k: row.get(k, "") for k in w.fieldnames})
os.replace(tmp, rp)
print(f"Wrote {n} Claude decisions. Backup: _state\\review_before_claude_2026-11-25.csv")
