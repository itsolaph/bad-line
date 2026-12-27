"""Re-score logged extractions with the current comparator (no API calls). Used on calib runs only."""
import json, os, sys, glob
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

orders = {o["id"]: o for o in B.load_orders()}
for run in sys.argv[1:]:
    log = os.path.join(B.DATA, "gate", run, "attempts.jsonl")
    changed, n, before, after = [], 0, 0, 0
    for l in open(log):
        e = json.loads(l)
        recs = []
        if e.get("stage") == "heldout":
            recs = [(e["condition"] + "/" + e["who"], e)]
        elif e.get("stage") in ("attempt", "original_probe"):
            recs = [("probe/%s/%s" % (e.get("attempt", "orig"), p["condition"]), p) for p in e["probes"]]
        for tag, r in recs:
            o = orders[e["order_id"]]
            if o["split"] != "calib":
                raise SystemExit("refusing to rescore non-calib order " + o["id"])
            c = B.compare(o["locked"], r["extracted"])
            n += 1; before += r["exact"]; after += c["exact"]
            if c["exact"] != r["exact"]:
                changed.append((e["order_id"], tag, r["exact"], c["exact"], r["transcript"][:140],
                                B.diff_text(r["diffs"]) if "diffs" in r else None, B.diff_text(c["diffs"])))
    print("==", run, "records", n, "exact before", before, "after", after)
    for x in changed:
        print("  ", x)
