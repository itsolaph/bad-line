import json, glob, sys, os
DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
p = sorted(glob.glob(DATA + "/gate/*" + sys.argv[1] + "*/summary.json"))[-1]
d = json.load(open(p))
s = d["summary"]
print(p)
for c, v in s["conditions"].items():
    print("%-16s base %2d rew %2d flips %d->%d omitted %d->%d rec %s reg %s" % (
        c, v["baseline_exact"], v["rewrite_exact"], v["baseline_neg_flips"], v["rewrite_neg_flips"],
        v["baseline_neg_omitted"], v["rewrite_neg_omitted"], v["recovered"], v["regressions"]))
print(s["latency_first_result_s"])
print(s["gate"])
print(s["usage"])
