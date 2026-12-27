"""Re-score logged extractions with the current comparator + grounding (no API calls).

  python3 scripts/rescore.py <calib run>...            # validation; refuses non-calib orders
  python3 scripts/rescore.py --posthoc <test run>...   # post-hoc note only, never used to tune anything
"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

args = sys.argv[1:]
posthoc = "--posthoc" in args
runs = [a for a in args if a != "--posthoc"]
orders = {o["id"]: o for o in B.load_orders()}
for run in runs:
    log = os.path.join(B.DATA, "gate", run, "attempts.jsonl")
    changed, n, before, after = [], 0, 0, 0
    held = {}
    for l in open(log):
        e = json.loads(l)
        recs = []
        if e.get("stage") == "heldout":
            recs = [(e["condition"] + "/" + e["who"], e)]
        elif e.get("stage") in ("attempt", "original_probe"):
            recs = [("probe/%s/%s" % (e.get("attempt", "orig"), p["condition"]), p) for p in e["probes"]]
        for tag, r in recs:
            o = orders[e["order_id"]]
            if o["split"] != "calib" and not posthoc:
                raise SystemExit("refusing to rescore non-calib order %s without --posthoc" % o["id"])
            c = B.compare(o["locked"], B.ground(r["extracted"], r["transcript"]))
            n += 1; before += r["exact"]; after += c["exact"]
            if e.get("stage") == "heldout":
                held[(e["order_id"], e["condition"], e["who"])] = (r["exact"], c["exact"])
            if c["exact"] != r["exact"]:
                changed.append((e["order_id"], tag, r["exact"], c["exact"], r["transcript"][:120], B.diff_text(c["diffs"])))
    print("==", run, "(POST-HOC)" if posthoc else "", "records", n, "exact before", before, "after", after)
    for x in changed:
        print("  ", x)
    for cond in ("cafe", "bad_line", "cafe_stress", "bad_line_stress"):
        for who in ("original", "rewrite"):
            v = [held[k] for k in held if k[1] == cond and k[2] == who]
            if v:
                print("   heldout %-16s %-8s logged %d -> rescored %d" % (cond, who, sum(a for a, _ in v), sum(b for _, b in v)))
