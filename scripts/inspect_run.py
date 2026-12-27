import json, sys, glob, os
DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
p = sorted(glob.glob(DATA + "/gate/*" + (sys.argv[1] if len(sys.argv) > 1 else "") + "*/summary.json"))[-1]
d = json.load(open(p))
print(p)
for r in d["rows"]:
    print("=====", r["id"], "accepted", r["accepted"], "attempts", r["n_attempts"], "chosen", r["chosen_attempt"], "orig_probe_exact", r["original_probe_exact"])
    print("ORIG:", r["original"])
    print("SCRIPT:", r["script"])
    for c in ("cafe", "bad_line"):
        for w in ("base", "rew"):
            x = r[w + "_" + c]
            if x:
                print("  %s %s exact=%s | %s | %s" % (c, w, x["exact"], x["transcript"], x["diffs"]))
# probe history
log = os.path.join(os.path.dirname(p), "attempts.jsonl")
for l in open(log):
    e = json.loads(l)
    if e.get("stage") == "attempt":
        print("ATT", e["order_id"], e["attempt"], e["probes_exact"], "/", e["probes_total"])
    if e.get("stage") == "rewrite_rejected":
        print("REJ", e["order_id"], e["attempt"], e["guard"], e["script"][:200])
